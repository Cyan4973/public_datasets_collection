"""Synthetic self-test for ovpq (no network, no data files).

Derived from the accepted self-test
datasets/cern_colliderml_r1_ttbar_pu200_tracker_hit_z_f32/scripts/selftest_minipq.py,
with snappy replaced by ZSTD and the column shape replaced by Overture's
connectors.list.element.at (OPTIONAL connectors / REPEATED list / OPTIONAL element /
OPTIONAL DOUBLE at: max definition level 4, max repetition level 1).

Covers:
  * Thrift compact: varints, zigzag, nested structs/lists, long field-id deltas
  * the RLE/bit-packed hybrid at bit widths 0-19 (random run/bit-packed mixes)
  * ZSTD page bodies through BOTH decode paths (stdlib compression.zstd and the
    `zstd -dc` CLI fallback), plus rejection of a corrupt frame
  * full column-chunk decoding of a connectors.list.element.at-shaped column with a
    PLAIN dictionary page, RLE_DICTIONARY pages, then PLAIN fallback mid-chunk,
    several data pages per chunk with rows split across pages, null lists (def 0),
    empty lists (def 1), null elements (def 2), null `at` (def 3) and values (def 4),
    in both DATA_PAGE v1 and DATA_PAGE_V2 layouts
  * decoding from ONLY the chunk's own byte range (RangeFile), page tiling via
    walk_pages(), truncated range and corrupted page rejection
  * the recipe's own value extractor (overture_at.extract_values): emits values only
    where def == 4, in stored order, and nothing for null/empty lists

Run: python3 -I -B scripts/selftest_ovpq.py
"""

from __future__ import annotations

import io
import os
import random
import shutil
import struct
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import ovpq  # noqa: E402
import overture_at  # noqa: E402

try:
    from compression import zstd as _czstd  # type: ignore
except Exception:  # pragma: no cover
    _czstd = None

ERRORS = (ovpq.ParquetError, ovpq.ThriftError, struct.error, IndexError, ValueError)


def uvarint(n):
    out = bytearray()
    while True:
        b = n & 0x7F
        n >>= 7
        if n:
            out.append(b | 0x80)
        else:
            out.append(b)
            return bytes(out)


def zz(n):
    return uvarint((n << 1) ^ (n >> 63))


class W:
    """Tiny compact-protocol struct writer: fields = [(fid, type, value)]."""

    @staticmethod
    def value(t, v):
        if t in (5, 6):
            return zz(v)
        if t == 8:
            return uvarint(len(v)) + v
        if t == 12:
            return W.struct(v)
        if t == 9:
            et, items = v
            h = (len(items) << 4 | et) if len(items) < 15 else (0xF0 | et)
            out = bytes([h]) + (uvarint(len(items)) if len(items) >= 15 else b"")
            return out + b"".join(W.value(et, x) for x in items)
        raise ValueError(t)

    @staticmethod
    def struct(fields):
        out = bytearray()
        last = 0
        for fid, t, v in fields:
            if t == "bool":
                tt = 1 if v else 2
                payload = b""
            else:
                tt = t
                payload = W.value(t, v)
            d = fid - last
            if 0 < d <= 15:
                out.append((d << 4) | tt)
            else:
                out.append(tt)
                out += zz(fid)
            out += payload
            last = fid
        out.append(0)
        return bytes(out)


def zstd_block(data, rng):
    level = rng.choice((1, 3, 9))
    if _czstd is not None:
        return _czstd.compress(bytes(data), level)
    proc = subprocess.run(["zstd", "-c", "-q", f"-{level}"], input=bytes(data), stdout=subprocess.PIPE, check=True)
    return proc.stdout


# ------------------------------------------------------------- thrift ----


def test_thrift():
    rng = random.Random(11)
    for _ in range(200):
        a, b = rng.randint(-(1 << 40), 1 << 40), rng.randint(0, 1 << 20)
        blob = W.struct([(1, 5, a), (2, 8, b"xyz"), (20, 6, b),
                         (21, 12, [(1, 9, (5, [rng.randint(-99, 99) for _ in range(rng.randint(0, 40))]))]),
                         (22, "bool", True), (23, "bool", False)])
        got = ovpq.CompactReader(blob).struct()
        assert got[1] == a and got[2] == b"xyz" and got[20] == b and got[22] is True and got[23] is False, got
        assert isinstance(got[21][1], list)
    try:
        ovpq.CompactReader(W.struct([(1, 8, b"abcdef")])[:-3]).struct()
    except ovpq.ThriftError:
        pass
    else:
        raise AssertionError("truncated thrift accepted")
    print("thrift ok cases=200")


# ------------------------------------------------------- hybrid encoder ----


def hybrid_encode(values, width, rng):
    """Reference RLE/bit-packed hybrid encoder with a random mix of runs."""
    out = bytearray()
    i, n = 0, len(values)
    byte_width = (width + 7) // 8
    while i < n:
        j = i
        while j < n and values[j] == values[i]:
            j += 1
        if (j - i >= 8 and rng.random() < 0.7) or n - i < 8 and rng.random() < 0.5:
            run = j - i if rng.random() < 0.8 else rng.randint(1, j - i)
            out += uvarint(run << 1) + values[i].to_bytes(byte_width, "little")
            i += run
            continue
        groups = rng.randint(1, max(1, (n - i) // 8)) if n - i >= 8 else 1
        chunk = list(values[i : i + groups * 8])
        chunk += [0] * (groups * 8 - len(chunk))
        acc = 0
        for k, v in enumerate(chunk):
            acc |= v << (k * width)
        out += uvarint((groups << 1) | 1) + acc.to_bytes(groups * width, "little")
        i += groups * 8
    return bytes(out)


def test_hybrid():
    rng = random.Random(7)
    cases = 0
    for width in (0, 1, 2, 3, 5, 8, 11, 16, 19):
        for _ in range(40):
            n = rng.randint(1, 600)
            hi = (1 << width) - 1
            vals = []
            while len(vals) < n:
                v = rng.randint(0, hi)
                vals += [v] * (rng.randint(1, 30) if rng.random() < 0.4 else 1)
            vals = vals[:n]
            enc = hybrid_encode(vals, width, rng)
            assert ovpq.rle_hybrid_ints(enc, 0, len(enc), width, n) == vals, (width, n)
            if width <= 8:
                assert bytes(ovpq.rle_hybrid_levels(enc, 0, len(enc), width, n)) == bytes(vals), (width, n)
            cases += 1
    try:
        ovpq.rle_hybrid_levels(uvarint(3) + b"\x01", 0, 2, 1, 16)
    except ovpq.ParquetError:
        pass
    else:
        raise AssertionError("truncated bit-packed run accepted")
    print(f"hybrid ok cases={cases}")


# ------------------------------------------------------------------ zstd ----


def test_zstd():
    rng = random.Random(5)
    data = b"".join(struct.pack("<d", rng.choice((0.0, 1.0, rng.random()))) for _ in range(5000))
    frame = zstd_block(data, rng)
    assert ovpq.zstd_decompress(frame) == data
    paths = ["stdlib" if ovpq._zstd is not None else "cli"]
    if ovpq._zstd is not None and shutil.which("zstd"):
        saved = ovpq._zstd
        ovpq._zstd = None
        try:
            assert ovpq.zstd_decompress(frame) == data
        finally:
            ovpq._zstd = saved
        paths.append("cli")
    bad = bytearray(frame)
    bad[len(bad) // 2] ^= 0xFF
    bad = bytes(bad[:-6])
    try:
        out = ovpq.zstd_decompress(bad)
    except Exception:
        pass
    else:
        assert out != data, "corrupt zstd frame decoded to the original"
    print(f"zstd ok paths={'+'.join(paths)}")


# ------------------------------------------------- synthetic parquet file ----


def page(ptype, unc, comp_payload, sub_fid, sub_fields):
    header = W.struct([(1, 5, ptype), (2, 5, unc), (3, 5, len(comp_payload)), (sub_fid, 12, sub_fields)])
    return header + comp_payload


def column_chunk(slots, dict_values, max_def, max_rep, v2, rng, page_slots):
    """Encode one ZSTD column chunk from slots = [(rep, def, value_bytes_or_None)].

    Values not in the dictionary force the PLAIN fallback from that page on.
    """
    out = bytearray()
    lookup = {v: i for i, v in enumerate(dict_values)}
    if dict_values:
        raw = b"".join(dict_values)
        out += page(2, len(raw), zstd_block(raw, rng), 7, [(1, 5, len(dict_values)), (2, 5, 0)])
    data_off = len(out)
    fallback = not dict_values
    rbw, dbw = max_rep.bit_length(), max_def.bit_length()
    idx_bw = max(1, (len(dict_values) - 1).bit_length()) if dict_values else 0
    i = 0
    while i < len(slots):
        n = min(page_slots, len(slots) - i)
        chunk = slots[i : i + n]
        i += n
        present = [s[2] for s in chunk if s[1] == max_def]
        if not fallback and any(v not in lookup for v in present):
            fallback = True
        rl = hybrid_encode([s[0] for s in chunk], rbw, rng) if max_rep else b""
        dl = hybrid_encode([s[1] for s in chunk], dbw, rng) if max_def else b""
        if fallback:
            enc, vals = 0, b"".join(present)
        else:
            enc = 8
            vals = bytes([idx_bw]) + hybrid_encode([lookup[v] for v in present], idx_bw, rng)
        nulls = sum(1 for s in chunk if s[1] != max_def)
        rows = sum(1 for s in chunk if s[0] == 0)
        if v2:
            hdr = [(1, 5, n), (2, 5, nulls), (3, 5, rows), (4, 5, enc), (5, 5, len(dl)), (6, 5, len(rl))]
            out += page(3, len(rl) + len(dl) + len(vals), rl + dl + zstd_block(vals, rng), 8, hdr)
        else:
            raw = b""
            if max_rep:
                raw += struct.pack("<I", len(rl)) + rl
            if max_def:
                raw += struct.pack("<I", len(dl)) + dl
            raw += vals
            out += page(0, len(raw), zstd_block(raw, rng), 5, [(1, 5, n), (2, 5, enc), (3, 5, 3), (4, 5, 3)])
    return bytes(out), bool(dict_values), data_off


def connector_slots(rows):
    """rows: None (null list) | [] (empty) | list of None (null element) | ("nullat",) | double bytes."""
    state = []
    for r in rows:
        if r is None:
            state.append((0, 0, None))
        elif not r:
            state.append((0, 1, None))
        else:
            for k, v in enumerate(r):
                rep = 0 if k == 0 else 1
                if v is None:
                    state.append((rep, 2, None))
                elif v == "nullat":
                    state.append((rep, 3, None))
                else:
                    state.append((rep, 4, v))
    return state


def build_file(rows, v2, rng, page_slots=37, dict_all=False):
    state = connector_slots(rows)
    present = [s[2] for s in state if s[1] == 4]
    dict_vals = list(dict.fromkeys(present if dict_all else present[: len(present) // 3]))
    body = bytearray(b"PAR1")
    name = [b"connectors", b"list", b"element", b"at"]
    blob, has_dict, data_off = column_chunk(state, dict_vals, 4, 1, v2, rng, page_slots)
    pad = bytes(rng.randrange(256) for _ in range(rng.randint(0, 50)))  # unrelated bytes before the chunk
    body += pad
    off = len(body)
    body += blob
    body += bytes(rng.randrange(256) for _ in range(17))  # unrelated bytes after the chunk
    md_fields = [(1, 5, 5), (2, 9, (5, [0, 3, 8])), (3, 9, (8, name)), (4, 5, 6), (5, 6, len(state)),
                 (6, 6, 0), (7, 6, len(blob)), (9, 6, off + data_off)]
    if has_dict:
        md_fields.append((11, 6, off))
    chunks = [[(2, 6, off), (3, 12, md_fields)]]
    schema = [
        [(4, 8, b"schema"), (5, 5, 1)],
        [(3, 5, 1), (4, 8, b"connectors"), (5, 5, 1), (6, 5, 3)],
        [(3, 5, 2), (4, 8, b"list"), (5, 5, 1)],
        [(3, 5, 1), (4, 8, b"element"), (5, 5, 1)],
        [(1, 5, 5), (3, 5, 1), (4, 8, b"at")],
    ]
    meta = W.struct([
        (1, 5, 2),
        (2, 9, (12, schema)),
        (3, 6, len(rows)),
        (4, 9, (12, [[(1, 9, (12, chunks)), (2, 6, 0), (3, 6, len(rows))]])),
        (6, 8, b"ovpq selftest"),
    ])
    body += meta + struct.pack("<I", len(meta)) + b"PAR1"
    return bytes(body), state


def check_file(blob, state, n_rows, label):
    meta, _ = ovpq.read_footer(blob[-65536:], len(blob))
    leaves = ovpq.schema_leaves(meta)
    leaf = leaves["connectors.list.element.at"]
    assert leaf == {"path": "connectors.list.element.at", "type": 5, "max_def": 4, "max_rep": 1}, leaf
    rg = ovpq.row_groups(meta)
    assert len(rg) == 1 and rg[0]["num_rows"] == n_rows
    col = rg[0]["columns"]["connectors.list.element.at"]
    want = (bytes(s[0] for s in state), bytes(s[1] for s in state), b"".join(s[2] for s in state if s[1] == 4))
    stats = {}
    got = ovpq.read_fixed_column(io.BytesIO(blob), col, leaf, stats)
    assert (bytes(got[0]), bytes(got[1]), got[2]) == want, (label, "full-file decode")
    start, length = ovpq.chunk_range(col)
    rf = ovpq.RangeFile(blob[start : start + length], start)
    assert ovpq.walk_pages(rf, col)["values"] == len(state)
    got2 = ovpq.read_fixed_column(rf, col, leaf)
    assert (bytes(got2[0]), bytes(got2[1]), got2[2]) == want, (label, "range decode")
    # the recipe's extractor: values only at def == 4, stored order, row count from rep == 0
    ex = overture_at.extract_values(got2[0], got2[1], got2[2], 4, 1)
    assert ex["values"] == want[2], label
    assert ex["rows"] == n_rows, (label, ex["rows"], n_rows)
    assert ex["def_counts"] == {d: want[1].count(d) for d in range(5)}, (label, ex["def_counts"])
    short = ovpq.RangeFile(blob[start : start + length - 1], start)
    try:
        ovpq.read_fixed_column(short, col, leaf)
    except ERRORS:
        pass
    else:
        raise AssertionError("truncated range decoded without error")
    bad = bytearray(blob)
    bad[col["data_page_offset"] + 40] ^= 0xFF
    try:
        r = ovpq.read_fixed_column(io.BytesIO(bytes(bad)), col, leaf)
    except Exception:
        pass
    else:
        assert (bytes(r[0]), bytes(r[1]), r[2]) != want, "corrupted page decoded to the original"
    return stats


def d(x):
    return struct.pack("<d", x)


def test_columns():
    rng = random.Random(2026)
    pool = [d(0.0), d(1.0)] + [d(round(rng.random(), 9)) for _ in range(60)]
    for v2 in (False, True):
        for page_slots in (37, 11):
            rows = []
            for r in range(120):
                if r < 60:  # dictionary-friendly half: 0/1 endpoints plus pooled interiors
                    rows.append([d(0.0)] + [rng.choice(pool) for _ in range(rng.randint(0, 3))] + [d(1.0)])
                else:  # values outside the dictionary force PLAIN fallback mid-chunk
                    rows.append([d(0.0)] + [d(round(rng.random(), 9)) for _ in range(rng.randint(0, 4))] + [d(1.0)])
            blob, state = build_file(rows, v2, rng, page_slots)
            stats = check_file(blob, state, len(rows), f"v2={v2} slots={page_slots}")
            assert stats.get("dictionary") == 1, stats
            assert any(k.endswith("_dict") for k in stats) and any(k.endswith("_plain") for k in stats), stats
            print(f"column ok v2={v2} page_slots={page_slots} pages={stats}")
            # the shape seen in the real files: one dictionary page + one all-dictionary data page
            blob, state = build_file(rows, v2, rng, 100000, dict_all=True)
            stats = check_file(blob, state, len(rows), f"v2={v2} single-page")
            assert set(stats) == {"dictionary", "v2_dict" if v2 else "v1_dict"}, stats
        # irregular rows: null list, empty list, null element, null at, single value, long list
        rows = [[d(0.0), d(1.0)], None, [], [d(0.0), None, d(1.0)], [d(0.25), "nullat", d(0.75)],
                [d(k / 40) for k in range(41)], [d(0.5)], None, [d(0.0), d(0.123456789), d(1.0)]]
        blob, state = build_file(rows, v2, rng, page_slots=5)
        check_file(blob, state, len(rows), f"irregular v2={v2}")
        print(f"irregular levels ok v2={v2}")
    # extractor on hand-written levels: null and empty lists emit nothing
    reps = bytes([0, 1, 0, 0, 0, 1, 1])
    defs = bytes([4, 4, 0, 1, 4, 3, 4])
    vals = d(0.0) + d(1.0) + d(0.0) + d(1.0)
    ex = overture_at.extract_values(reps, defs, vals, 4, 1)
    assert ex["values"] == vals and ex["rows"] == 4 and ex["def_counts"] == {0: 1, 1: 1, 2: 0, 3: 1, 4: 4}, ex
    try:
        overture_at.extract_values(reps, defs, vals + d(0.5), 4, 1)
    except ValueError:
        pass
    else:
        raise AssertionError("value/def mismatch accepted")
    # RangeFile must refuse reads outside the stored range
    rf = ovpq.RangeFile(b"abcdef", 100)
    rf.seek(102)
    assert rf.read(3) == b"cde" and rf.read(10) == b"f"
    for bad_pos in (99, 107):
        try:
            rf.seek(bad_pos)
        except ovpq.ParquetError:
            pass
        else:
            raise AssertionError("RangeFile seek outside range accepted")
    print("extractor + rangefile ok")


if __name__ == "__main__":
    test_thrift()
    test_hybrid()
    test_zstd()
    test_columns()
    print("selftest ok")
