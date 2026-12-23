"""Synthetic self-test for hydropq + hydro_z decoding (no network, no data files).

Builds GeoParquet files in pure Python (Thrift compact writer, snappy encoder
with literals and overlapping / 1-, 2- and 4-byte-offset copies, RLE/bit-packed
hybrid encoder) shaped like the NOAA OCS sounding files (OPTIONAL FLOAT
Uncertainty, OPTIONAL INT32 Classification, OPTIONAL BYTE_ARRAY WKB PointZ
geometry, one row group), then checks that the geometry column decodes to the
exact WKB rows in stored order for:

  * dictionary page + one RLE_DICTIONARY page (pyarrow's small-file shape)
  * dictionary page + RLE_DICTIONARY pages + PLAIN fallback pages (dictionary cap)
  * mixed dictionary / PLAIN pages interleaved, RLE and bit-packed index runs,
    index bit widths 1..17, definition levels as RLE runs and as bit-packed groups
  * UNCOMPRESSED and SNAPPY codecs

and that it rejects: null geometries, 21-byte (2D) WKB, big-endian WKB, a
non-PointZ type code, out-of-range dictionary indices, DATA_PAGE_V2 pages,
corrupt snappy, a truncated chunk and trailing bytes in a chunk. Finally the
recipe-level decode_survey()/value_policy() run end to end on a synthetic file
(pinned size/sha256/md5, geo metadata with EPSG:6343, footer statistics) and
reject a wrong CRS, an off-lattice Z, positive-median Z and wrong statistics.

Run: python3 -I scripts/selftest_hydropq.py
"""

from __future__ import annotations

import hashlib
import json
import os
import random
import struct
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import hydro_z  # noqa: E402
import hydropq  # noqa: E402

# ------------------------------------------------------------ encoders ----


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


def zigzag(n):
    return (n << 1) ^ (n >> 63)


class TW:
    """Tiny Thrift compact writer. Struct = list of (field_id, kind, value)."""

    @staticmethod
    def value(kind, v):
        if kind == "i32" or kind == "i64":
            return uvarint(zigzag(v))
        if kind == "bin":
            return uvarint(len(v)) + v
        if kind == "struct":
            return TW.struct(v)
        if kind.startswith("list:"):
            ek = kind[5:]
            et = TW.TYPES[ek]
            head = bytes([(len(v) << 4) | et]) if len(v) < 15 else bytes([0xF0 | et]) + uvarint(len(v))
            return head + b"".join(TW.value(ek, x) for x in v)
        raise ValueError(kind)

    TYPES = {"i32": 5, "i64": 6, "bin": 8, "struct": 12}

    @staticmethod
    def struct(fields):
        out = bytearray()
        last = 0
        for fid, kind, v in fields:
            if kind == "bool":
                t = 1 if v else 2
                body = b""
            else:
                t = 9 if kind.startswith("list:") else TW.TYPES[kind]
                body = TW.value(kind, v)
            delta = fid - last
            assert 0 < delta <= 15
            out.append((delta << 4) | t)
            out += body
            last = fid
        out.append(0)
        return bytes(out)


def snappy_compress(data, rng):
    """Valid (not optimal) snappy: literals mixed with copies of every tag kind."""
    out = bytearray(uvarint(len(data)))
    pos = 0
    n = len(data)
    while pos < n:
        # try a copy from a recent identical run
        best = 0
        best_off = 0
        if pos >= 4:
            for off in (1, 2, 4, 29, 33, 58, 300, 2100, 70000):
                if off > pos:
                    continue
                ln = 0
                while pos + ln < n and ln < 64 and data[pos + ln] == data[pos + ln - off]:
                    ln += 1
                if ln > best:
                    best, best_off = ln, off
        if best >= 4:
            ln, off = best, best_off
            if ln <= 11 and off < 2048 and rng.random() < 0.5:
                out.append(1 | ((ln - 4) << 2) | ((off >> 8) << 5))
                out.append(off & 0xFF)
            elif off < 65536 and rng.random() < 0.8:
                out.append(2 | ((ln - 1) << 2))
                out += off.to_bytes(2, "little")
            else:
                out.append(3 | ((ln - 1) << 2))
                out += off.to_bytes(4, "little")
            pos += ln
            continue
        ln = min(n - pos, rng.choice([1, 5, 30, 61, 200, 70000]))
        chunk = data[pos : pos + ln]
        m = ln - 1
        if m < 60:
            out.append(m << 2)
        else:
            nb = (m.bit_length() + 7) // 8
            out.append((59 + nb) << 2)
            out += m.to_bytes(nb, "little")
        out += chunk
        pos += ln
    return bytes(out)


def rle_hybrid(values, bit_width, rng):
    """Encode ints with a random mix of RLE runs and bit-packed groups."""
    out = bytearray()
    i = 0
    n = len(values)
    bw_bytes = (bit_width + 7) // 8
    while i < n:
        run = 1
        while i + run < n and values[i + run] == values[i]:
            run += 1
        if run >= 8 and rng.random() < 0.8:
            out += uvarint(run << 1)
            out += values[i].to_bytes(bw_bytes, "little") if bw_bytes else b""
            i += run
            continue
        groups = rng.randint(1, 3)
        take = values[i : i + groups * 8]
        groups = (len(take) + 7) // 8
        take = take + [0] * (groups * 8 - len(take))
        out += uvarint((groups << 1) | 1)
        acc = 0
        for k, v in enumerate(take):
            acc |= v << (k * bit_width)
        out += acc.to_bytes(groups * bit_width, "little")
        i += groups * 8
    return bytes(out)


def wkb(x, y, z):
    return b"\x01" + struct.pack("<I", 1001) + struct.pack("<3d", x, y, z)


def plain_ba(vals):
    return b"".join(struct.pack("<I", len(v)) + v for v in vals)


# ------------------------------------------------------- file builder ----


def build_chunk(rows, plan, codec, rng, *, def_override=None, v2=False):
    """plan: list of ("dict", n) / ("plain", n) data pages; dictionary = distinct rows of dict pages."""
    dict_vals = []
    dict_index = {}
    pages = []
    pos = 0
    for kind, n in plan:
        part = rows[pos : pos + n]
        pos += n
        if kind == "dict":
            for r in part:
                if r not in dict_index:
                    dict_index[r] = len(dict_vals)
                    dict_vals.append(r)
        pages.append((kind, part))
    assert pos == len(rows)
    out = bytearray()

    def emit(ptype, raw, extra_fields):
        body = snappy_compress(raw, rng) if codec == 1 else raw
        hdr = TW.struct([(1, "i32", ptype), (2, "i32", len(raw)), (3, "i32", len(body))] + extra_fields)
        out.extend(hdr + body)

    if dict_vals:
        emit(2, plain_ba(dict_vals), [(7, "struct", [(1, "i32", len(dict_vals)), (2, "i32", 0)])])
    for kind, part in pages:
        n = len(part)
        defs = def_override(n) if def_override else [1] * n
        lv = rle_hybrid(defs, 1, rng)
        present = [r for r, d in zip(part, defs) if d]
        if kind == "dict":
            bw = max(1, (len(dict_vals) - 1).bit_length())
            vals = bytes([bw]) + rle_hybrid([dict_index[r] for r in present], bw, rng)
            enc = 8
        else:
            vals = plain_ba(present)
            enc = 0
        if v2:
            raw_vals = snappy_compress(vals, rng) if codec == 1 else vals
            hdr = TW.struct([(1, "i32", 3), (2, "i32", len(lv) + len(vals)), (3, "i32", len(lv) + len(raw_vals)),
                             (8, "struct", [(1, "i32", n), (2, "i32", 0), (3, "i32", n), (4, "i32", enc),
                                            (5, "i32", len(lv)), (6, "i32", 0)])])
            out.extend(hdr + lv + raw_vals)
            continue
        raw = struct.pack("<I", len(lv)) + lv + vals
        emit(0, raw, [(5, "struct", [(1, "i32", n), (2, "i32", enc), (3, "i32", 3), (4, "i32", 3)])])
    return bytes(out), bool(dict_vals)


def build_file(rows, plan, codec=1, seed=0, *, epsg=6343, def_override=None, v2=False, stats=None, bbox=None):
    rng = random.Random(seed)
    n = len(rows)
    buf = bytearray(b"PAR1")
    cols = []
    # Uncertainty FLOAT and Classification INT32: single PLAIN v1 page each
    for name, ptype, fmt, vals in (("Uncertainty", 4, "<f", [0.25] * n), ("Classification", 1, "<i", [0] * n)):
        lv = rle_hybrid([1] * n, 1, rng)
        raw = struct.pack("<I", len(lv)) + lv + b"".join(struct.pack(fmt, v) for v in vals)
        body = snappy_compress(raw, rng) if codec == 1 else raw
        hdr = TW.struct([(1, "i32", 0), (2, "i32", len(raw)), (3, "i32", len(body)),
                         (5, "struct", [(1, "i32", n), (2, "i32", 0), (3, "i32", 3), (4, "i32", 3)])])
        off = len(buf)
        buf += hdr + body
        cols.append((name, ptype, off, None, len(hdr) + len(body), len(raw) + len(hdr), {}))
    chunk, has_dict = build_chunk(rows, plan, codec, rng, def_override=def_override, v2=v2)
    off = len(buf)
    buf += chunk
    if stats is None:
        stats = {3: 0, 5: max(rows), 6: min(rows)}
    # data_page_offset: after the dictionary page when there is one (only start offset matters here)
    cols.append(("geometry", 6, off, off if has_dict else None, len(chunk), len(chunk), stats))
    xs = [struct.unpack_from("<d", r, 5)[0] for r in rows]
    ys = [struct.unpack_from("<d", r, 13)[0] for r in rows]
    if bbox is None:
        bbox = [min(xs), min(ys), max(xs), max(ys)]
    geo = {"version": "1.0.0", "primary_column": "geometry",
           "columns": {"geometry": {"encoding": "WKB", "geometry_types": ["Point"], "bbox": bbox,
                                    "crs": {"type": "ProjectedCRS", "name": "synthetic",
                                            "id": {"authority": "EPSG", "code": epsg}}}}}
    schema = [[(4, "bin", b"schema"), (5, "i32", 3)]]
    for name, ptype, *_ in cols:
        schema.append([(1, "i32", ptype), (3, "i32", 1), (4, "bin", name.encode())])
    ccs = []
    for name, ptype, start, dict_off, comp, unc, st in cols:
        md = [(1, "i32", ptype), (2, "list:i32", [0, 3, 8]), (3, "list:bin", [name.encode()]), (4, "i32", codec),
              (5, "i64", n), (6, "i64", unc), (7, "i64", comp), (9, "i64", start)]
        if dict_off is not None:
            md.append((11, "i64", dict_off))
        if st:
            sf = []
            if 3 in st:
                sf.append((3, "i64", st[3]))
            if 5 in st:
                sf.append((5, "bin", st[5]))
            if 6 in st:
                sf.append((6, "bin", st[6]))
            md.append((12, "struct", sf))
        ccs.append([(2, "i64", start), (3, "struct", md)])
    meta = TW.struct([
        (1, "i32", 2), (2, "list:struct", schema), (3, "i64", n),
        (4, "list:struct", [[(1, "list:struct", ccs), (2, "i64", len(buf)), (3, "i64", n)]]),
        (5, "list:struct", [[(1, "bin", b"geo"), (2, "bin", json.dumps(geo).encode())]]),
        (6, "bin", b"parquet-cpp-arrow version 15.0.1"),
    ])
    buf += meta + struct.pack("<I", len(meta)) + b"PAR1"
    return bytes(buf)


# ---------------------------------------------------------------- tests ----


def make_rows(n, seed, distinct=None):
    rng = random.Random(seed)
    zs = [-(rng.randint(1000, 19000)) / 1000 for _ in range(distinct or n)]
    rows = []
    x, y = 668641.87, 3084870.161
    for i in range(n):
        x += rng.choice([-1.023, 0.5, 2.0, 0.001])
        y += rng.choice([-0.436, 0.25, 1.0])
        z = zs[i % len(zs)] if distinct else zs[i]
        if i % 7 == 0 and i:
            z = struct.unpack_from("<d", rows[-1], 21)[0]  # repeats
        rows.append(wkb(round(x, 3), round(y, 3), z))
    return rows


def decode(buf):
    meta, _ = hydropq.read_footer(buf)
    leaves = hydropq.schema_leaves(meta)
    col = hydropq.row_groups(meta)[0]["columns"]["geometry"]
    st = {}
    rows = hydropq.read_wkb_column(buf, col, leaves["geometry"], st)
    return rows, st


def expect_fail(label, fn, exc=(hydropq.ParquetError, hydropq.SnappyError, hydropq.ThriftError, hydro_z.RecipeError)):
    try:
        fn()
    except exc:
        return
    raise AssertionError(f"{label}: expected a failure")


def test_snappy():
    rng = random.Random(1)
    for trial in range(30):
        n = rng.choice([0, 1, 7, 100, 5000, 90000])
        data = bytes(rng.choice(b"ab\x00\xff") for _ in range(n)) if trial % 2 else os.urandom(n)
        enc = snappy_compress(data, rng)
        assert hydropq.snappy_decompress(enc) == data
    expect_fail("snappy bad offset", lambda: hydropq.snappy_decompress(uvarint(8) + bytes([2 | (7 << 2)]) + b"\x09\x00"))
    expect_fail("snappy length", lambda: hydropq.snappy_decompress(uvarint(9) + bytes([4 << 2]) + b"abcde"))


def test_rle():
    rng = random.Random(2)
    for bw in range(0, 18):
        for _ in range(5):
            n = rng.randint(1, 500)
            vals = [rng.choice([0, (1 << bw) - 1 if bw else 0, rng.getrandbits(bw) if bw else 0]) for _ in range(n)]
            enc = rle_hybrid(vals, bw, rng)
            assert hydropq.rle_hybrid_ints(enc, 0, len(enc), bw, n) == vals, bw


def test_columns():
    cases = [
        ("small dict", make_rows(3000, 3, distinct=400), [("dict", 3000)]),
        ("dict + fallback", make_rows(5000, 4), [("dict", 1200), ("dict", 1300), ("plain", 1500), ("plain", 1000)]),
        ("mixed", make_rows(4000, 5, distinct=900), [("plain", 333), ("dict", 1000), ("plain", 7), ("dict", 2660)]),
        ("plain only", make_rows(1500, 6), [("plain", 1500)]),
        ("wide index", make_rows(70000, 7, distinct=70000), [("dict", 69000), ("plain", 1000)]),
    ]
    for label, rows, plan in cases:
        for codec in (0, 1):
            buf = build_file(rows, plan, codec, seed=len(rows) + codec)
            got, st = decode(buf)
            assert got == rows, f"{label} codec {codec}: row mismatch"
            assert hydropq.wkb_z_bytes(got) == b"".join(r[21:29] for r in rows)
            assert set(st) <= {"dictionary", "v1_dict", "v1_plain"}, st
    # definition levels written as bit-packed groups (all ones) still decode
    rows = make_rows(2000, 8, distinct=100)
    buf = build_file(rows, [("dict", 2000)], 1, seed=9)
    assert decode(buf)[0] == rows


def test_rejections():
    rows = make_rows(1000, 10, distinct=50)

    def nulls(n):
        d = [1] * n
        d[n // 2] = 0
        return d

    expect_fail("null geometry", lambda: decode(build_file(rows, [("dict", 1000)], def_override=nulls)))
    expect_fail("v2 page", lambda: decode(build_file(rows, [("dict", 1000)], v2=True)))
    bad2d = [b"\x01" + struct.pack("<I", 1) + struct.pack("<2d", 1.0, 2.0)] + rows[1:]
    expect_fail("2D WKB", lambda: decode(build_file(bad2d, [("plain", 1000)], stats={3: 0, 5: b"x", 6: b"y"})))
    bad_be = [b"\x00" + rows[0][1:]] + rows[1:]
    expect_fail("big-endian WKB", lambda: decode(build_file(bad_be, [("dict", 1000)])))
    bad_type = [b"\x01" + struct.pack("<I", 3001) + rows[0][5:]] + rows[1:]
    expect_fail("PointZM type", lambda: decode(build_file(bad_type, [("plain", 1000)])))
    good = build_file(rows, [("dict", 600), ("plain", 400)], codec=0)
    meta, start = hydropq.read_footer(good)
    col = hydropq.row_groups(meta)[0]["columns"]["geometry"]
    leaf = hydropq.schema_leaves(meta)["geometry"]
    short = dict(col, compressed=col["compressed"] - 3)
    expect_fail("truncated chunk", lambda: hydropq.read_wkb_column(good, short, leaf))
    longer = dict(col, compressed=col["compressed"] + 4)
    expect_fail("trailing bytes", lambda: hydropq.read_wkb_column(good, longer, leaf))
    # flip one byte inside a snappy-compressed page payload
    sn = bytearray(build_file(rows, [("plain", 1000)], codec=1))
    m2, _ = hydropq.read_footer(bytes(sn))
    c2 = hydropq.row_groups(m2)[0]["columns"]["geometry"]
    p = c2["data_page_offset"] + 40
    sn[p] ^= 0xFF
    expect_fail("corrupt snappy", lambda: hydropq.read_wkb_column(bytes(sn), c2, leaf))
    # dictionary index out of range: build with dict of 50, then corrupt the dictionary count
    rows3 = make_rows(64, 11, distinct=64)
    buf = bytearray(build_file(rows3, [("dict", 64)], codec=0))
    m3, _ = hydropq.read_footer(bytes(buf))
    c3 = hydropq.row_groups(m3)[0]["columns"]["geometry"]
    # rebuild the dictionary page with only the first 32 entries but the same index page
    rng = random.Random(0)
    chunk_bytes, _ = build_chunk(rows3, [("dict", 64)], 0, rng)
    r = hydropq.CompactReader(chunk_bytes, 0)
    r.struct()
    dict_end = r.pos + 64 * 33
    small_dict = plain_ba(rows3[:32])
    hdr = TW.struct([(1, "i32", 2), (2, "i32", len(small_dict)), (3, "i32", len(small_dict)),
                     (7, "struct", [(1, "i32", 32), (2, "i32", 0)])])
    newchunk = hdr + small_dict + chunk_bytes[dict_end:]
    fake = dict(c3, data_page_offset=0, dictionary_page_offset=0, compressed=len(newchunk))
    expect_fail("index out of range", lambda: hydropq.read_wkb_column(newchunk, fake, hydropq.schema_leaves(m3)["geometry"]))


def survey_row_for(buf):
    return {"survey_id": "E99999", "size": len(buf), "sha256": hashlib.sha256(buf).hexdigest(),
            "etag": hashlib.md5(buf).hexdigest()}


def run_survey(buf, row=None):
    with tempfile.TemporaryDirectory() as td:
        p = os.path.join(td, "s.parquet")
        open(p, "wb").write(buf)
        info = hydro_z.decode_survey(p, row or survey_row_for(buf))
        xyz = hydropq.wkb_xyz(info["rows"])
        return info, hydro_z.value_policy("E99999", xyz, info["bbox"])


def test_recipe_level():
    rows = make_rows(5000, 12, distinct=1500)
    buf = build_file(rows, [("dict", 2000), ("dict", 1000), ("plain", 2000)], codec=1)
    info, s = run_survey(buf)
    assert info["rows"] == rows and s["distinct_values"] > 100
    stored = hydropq.wkb_z_bytes(info["rows"])
    zs = struct.unpack(f"<{len(rows)}d", stored)
    assert struct.pack(f"<{len(zs)}d", *zs) == stored
    expect_fail("pinned sha", lambda: run_survey(buf, dict(survey_row_for(buf), sha256="0" * 64)))
    expect_fail("wrong CRS", lambda: run_survey(build_file(rows, [("dict", 5000)], epsg=26914)))
    expect_fail("stats mismatch", lambda: run_survey(build_file(rows, [("dict", 5000)], stats={3: 0, 5: rows[0], 6: rows[1]})))
    expect_fail("bbox mismatch", lambda: run_survey(build_file(rows, [("dict", 5000)], bbox=[0, 0, 1, 1])))
    off = list(rows)
    off[10] = off[10][:21] + struct.pack("<d", -5.0004)
    expect_fail("off lattice", lambda: run_survey(build_file(off, [("plain", 5000)])))
    # in range [-40, 5] but mostly above MLLW: the survey sign convention check must fire
    pos = [r[:21] + struct.pack("<d", 1.234 if i % 5 < 3 else -3.0) for i, r in enumerate(rows)]
    expect_fail("positive median", lambda: run_survey(build_file(pos, [("plain", 5000)])))
    expect_fail("too few", lambda: run_survey(build_file(rows[:500], [("plain", 500)])))
    # same points, randomly permuted row order: the order-regime check must fire
    shuffled = list(rows)
    random.Random(5).shuffle(shuffled)
    expect_fail("random spatial permutation", lambda: run_survey(build_file(shuffled, [("plain", 5000)])))
    assert s["local_step_fraction"] >= hydro_z.MIN_LOCAL_STEP_FRACTION
    # tick-lattice regime (repair 2): a metric ~1 cm grid passes, 0.1 ft steps rounded to mm fail
    rng = random.Random(13)
    cm = [r[:21] + struct.pack("<d", -rng.randint(100, 1900) * 10 / 1000) for r in rows]
    _, s_cm = run_survey(build_file(cm, [("dict", 3000), ("plain", 2000)]))
    assert s_cm["ft_lattice_share"] < hydro_z.MAX_FT_LATTICE_SHARE, s_cm["ft_lattice_share"]
    assert s["ft_lattice_share"] < hydro_z.MAX_FT_LATTICE_SHARE
    ft = [r[:21] + struct.pack("<d", round(-rng.randint(33, 620) * 30.48) / 1000) for r in rows]
    for r in ft:
        z = struct.unpack_from("<d", r, 21)[0]
        assert round(z * 1000) / 1000 == z  # on the mm lattice, so only the ft check can catch it
    expect_fail("feet-derived lattice", lambda: run_survey(build_file(ft, [("dict", 3000), ("plain", 2000)])))
    assert hydro_z.ft_lattice_share({round(-k * 30.48) / 1000 for k in range(33, 620)}) == 1.0


def main():
    test_snappy()
    test_rle()
    test_columns()
    test_rejections()
    test_recipe_level()
    print("selftest_hydropq: ok")


if __name__ == "__main__":
    main()
