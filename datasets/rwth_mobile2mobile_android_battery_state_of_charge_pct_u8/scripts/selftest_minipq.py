"""Synthetic self-test for minipq + rwth_soc (no network, no data files).

Covers the RLE/bit-packed hybrid at bit widths 0-19 (random run/bit-packed
mixes), then full decoding of synthetic parquet files in both release layouts:

  release 2026-04     OPTIONAL INT64 timestamp (TIMESTAMP(NANOS)) and OPTIONAL
                      INT64 state_of_charge, one row group (DuckDB layout)
  release 2026-04-09  REQUIRED INT64 timestamp (TIMESTAMP(MICROS)), OPTIONAL
                      DOUBLE state_of_charge, OPTIONAL BYTE_ARRAY kind (footer
                      statistics only), several row groups (Arrow layout)

for codecs UNCOMPRESSED / GZIP / ZSTD, DATA_PAGE v1 and v2, with and without a
dictionary page (RLE_DICTIONARY pages that fall back to PLAIN), and pages split
at arbitrary row counts. It checks the stable timestamp sort against a
reference and the row/device policy: null and Integer.MIN_VALUE sentinel rows
dropped and counted (excluded above 1%), exact duplicate rows dropped,
conflicting duplicates / non-integer / out-of-range SOC / non-'cycling' kind /
short or constant devices excluded, wrong timestamp unit or SOC type fatal, and
a corrupted ZSTD page rejected.

Run: python3 -I scripts/selftest_minipq.py
"""

from __future__ import annotations

import os
import random
import struct
import sys
import zlib

from compression import zstd

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import minipq  # noqa: E402
import rwth_soc  # noqa: E402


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
        chunk += [0] * (groups * 8 - len(chunk))  # padding only possible at the very end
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
            got = minipq.rle_hybrid_ints(enc, 0, len(enc), width, n)
            assert got == vals, (width, n)
            if width <= 8:
                lev = minipq.rle_hybrid_levels(enc, 0, len(enc), width, n)
                assert bytes(lev) == bytes(vals), (width, n)
            cases += 1
    try:
        minipq.rle_hybrid_levels(uvarint(3) + b"\x01", 0, 2, 1, 16)
    except minipq.ParquetError:
        pass
    else:
        raise AssertionError("truncated bit-packed run accepted")
    print(f"hybrid ok cases={cases}")


# ------------------------------------------------ synthetic parquet files ----


def compress(codec, raw):
    if codec == 0:
        return bytes(raw)
    if codec == 2:
        c = zlib.compressobj(wbits=31)
        return c.compress(raw) + c.flush()
    if codec == 6:
        return zstd.compress(raw)
    raise ValueError(codec)


def page(ptype, unc, comp_payload, sub_fid, sub_fields):
    header = W.struct([(1, 5, ptype), (2, 5, unc), (3, 5, len(comp_payload)), (sub_fid, 12, sub_fields)])
    return header + comp_payload


def column_chunk(values, fmt, required, codec, v2, rng, page_rows, use_dict, nulls=()):
    """One flat fixed-width column chunk: optional dictionary page, then
    RLE_DICTIONARY data pages that fall back to PLAIN once a value is missing from
    the dictionary. `values` may hold None (null) when not `required`."""
    out = bytearray()
    enc_vals = [None if v is None else struct.pack("<" + fmt, v) for v in values]
    present_all = [v for v in enc_vals if v is not None]
    dict_vals = list(dict.fromkeys(present_all[: len(present_all) // 2])) if use_dict else []
    lookup = {v: i for i, v in enumerate(dict_vals)}
    if dict_vals:
        raw = b"".join(dict_vals)
        out += page(2, len(raw), compress(codec, raw), 7, [(1, 5, len(dict_vals)), (2, 5, 0)])
    data_off = len(out)
    fallback = not dict_vals
    idx_bw = max(1, (len(dict_vals) - 1).bit_length()) if dict_vals else 0
    i = 0
    while i < len(values):
        n = min(page_rows, len(values) - i)
        defs = [0 if enc_vals[i + k] is None else 1 for k in range(n)]
        present = [enc_vals[i + k] for k in range(n) if defs[k]]
        i += n
        if not fallback and any(v not in lookup for v in present):
            fallback = True
        dl = b"" if required else hybrid_encode(defs, 1, rng)
        if fallback:
            enc, vals = 0, b"".join(present)
        else:
            enc = 8
            vals = bytes([idx_bw]) + hybrid_encode([lookup[v] for v in present], idx_bw, rng)
        if v2:
            comp = compress(codec, vals)
            hdr = [(1, 5, n), (2, 5, n - len(present)), (3, 5, n), (4, 5, enc), (5, 5, len(dl)), (6, 5, 0)]
            out += page(3, len(dl) + len(vals), dl + comp, 8, hdr)
        else:
            raw = (b"" if required else struct.pack("<I", len(dl)) + dl) + vals
            out += page(0, len(raw), compress(codec, raw), 5, [(1, 5, n), (2, 5, enc), (3, 5, 3), (4, 5, 3)])
    return bytes(out), bool(dict_vals), data_off


def build_file(ts, soc, codec, v2, rng, page_rows=50, use_dict=True, release=rwth_soc.R1, n_rg=1,
               kinds=None, ts_unit=None, soc_type=None):
    """Synthetic parquet in the given release layout. `soc` may hold None (null).
    kinds: per-row-group (min, max, null_count) footer statistics for `kind`."""
    r2 = release == rwth_soc.R2
    soc_type = soc_type or (5 if r2 else 2)
    ts_unit = ts_unit or ("MICROS" if r2 else "NANOS")
    unit_fid = {"MILLIS": 1, "MICROS": 2, "NANOS": 3}[ts_unit]
    kinds = kinds or [(b"cycling", b"cycling", 0)] * n_rg
    body = bytearray(b"PAR1")
    bounds = [len(ts) * k // n_rg for k in range(n_rg + 1)]
    rgs = []
    for g in range(n_rg):
        a, b = bounds[g], bounds[g + 1]
        chunks = []
        cols = ((b"timestamp", ts[a:b], "q", 2, r2), (b"state_of_charge", soc[a:b], "q" if soc_type == 2 else "d", soc_type, False))
        for name, vals, fmt, ptype, required in cols:
            blob, has_dict, data_off = column_chunk(vals, fmt, required, codec, v2, rng, page_rows, use_dict)
            off = len(body)
            body += blob
            md = [(1, 5, ptype), (2, 9, (5, [0, 3, 8])), (3, 9, (8, [name])), (4, 5, codec), (5, 6, len(vals)),
                  (6, 6, 0), (7, 6, len(blob)), (9, 6, off + data_off)]
            if has_dict:
                md.append((11, 6, off))
            chunks.append([(2, 6, off), (3, 12, md)])
        if r2:  # kind: footer statistics only (never decoded; offsets point at a dummy byte)
            kmin, kmax, knull = kinds[g]
            st = [(3, 6, knull)] + ([(5, 8, kmax)] if kmax is not None else []) + ([(6, 8, kmin)] if kmin is not None else [])
            md = [(1, 5, 6), (2, 9, (5, [0, 3, 8])), (3, 9, (8, [b"kind"])), (4, 5, codec), (5, 6, b - a),
                  (6, 6, 1), (7, 6, 1), (9, 6, 4), (12, 12, st)]
            chunks.append([(2, 6, 4), (3, 12, md)])
        rgs.append([(1, 9, (12, chunks)), (2, 6, 0), (3, 6, b - a)])
    if r2:
        ts_logical = (10, 12, [(8, 12, [(1, "bool", True), (2, 12, [(unit_fid, 12, [])])])])
        schema = [
            [(3, 5, 0), (4, 8, b"schema"), (5, 5, 4)],
            [(1, 5, 6), (3, 5, 0), (4, 8, b"cell_id"), (6, 5, 0)],
            [(1, 5, 2), (3, 5, 0), (4, 8, b"timestamp"), ts_logical],
            [(1, 5, soc_type), (3, 5, 1), (4, 8, b"state_of_charge")],
            [(1, 5, 6), (3, 5, 1), (4, 8, b"kind"), (6, 5, 0)],
        ]
    else:
        ts_logical = (10, 12, [(8, 12, [(1, "bool", False), (2, 12, [(unit_fid, 12, [])])])])
        schema = [
            [(3, 5, 0), (4, 8, b"duckdb_schema"), (5, 5, 3)],
            [(1, 5, 2), (3, 5, 1), (4, 8, b"timestamp"), ts_logical],
            [(1, 5, 6), (3, 5, 1), (4, 8, b"manufacturer"), (6, 5, 0)],  # BYTE_ARRAY, no chunk needed
            [(1, 5, soc_type), (3, 5, 1), (4, 8, b"state_of_charge"), (6, 5, 18)],
        ]
    meta = W.struct([
        (1, 5, 1),
        (2, 9, (12, schema)),
        (3, 6, len(ts)),
        (4, 9, (12, rgs)),
        (6, 8, b"rwth selftest"),
    ])
    body += meta + struct.pack("<I", len(meta)) + b"PAR1"
    return bytes(body)


def synthetic_log(rng, n, scale=1_000):
    """Staircase SOC with ~11 s cadence and a few upload-batch backward jumps."""
    t0 = 1_773_586_123_205_000_000 // scale
    ts = [t0 + k * (11_000_000_000 // scale) + rng.randint(-5_000_000 // scale, 5_000_000 // scale) for k in range(n)]
    soc, s = [], rng.randint(20, 100)
    for _ in range(n):
        r = rng.random()
        if r < 0.02:
            s = max(0, s - 1)
        elif r < 0.03:
            s = min(100, s + 1)
        soc.append(s)
    pairs = list(zip(ts, soc))
    # move a few blocks out of order (stored order holds backward jumps)
    for _ in range(4):
        a = rng.randrange(0, n - 40)
        blk = pairs[a : a + 30]
        del pairs[a : a + 30]
        b = rng.randrange(0, len(pairs))
        pairs[b:b] = blk
    return [p[0] for p in pairs], [p[1] for p in pairs], bytes(s for _, s in sorted(zip(ts, soc)))


def run(blob, release):
    ts, soc, unit = rwth_soc.decode_member(blob, "synthetic", release)
    return ts, soc, unit, rwth_soc.sample_from_member(ts, soc, unit, "synthetic")


def test_files():
    rng = random.Random(2026)
    for release, scale in ((rwth_soc.R1, 1), (rwth_soc.R2, 1_000)):
        for codec in (0, 2, 6):
            for v2 in (False, True):
                for use_dict in (True, False):
                    n = rng.randint(1200, 3000)
                    ts, soc, expected = synthetic_log(rng, n, scale)
                    src = soc if release == rwth_soc.R1 else [float(v) for v in soc]
                    n_rg = 1 if release == rwth_soc.R1 else rng.randint(2, 5)
                    blob = build_file(ts, src, codec, v2, rng, page_rows=rng.choice([97, 500, 4096]),
                                      use_dict=use_dict, release=release, n_rg=n_rg)
                    got_ts, got_soc, unit, (data, st) = run(blob, release)
                    assert got_ts == ts and got_soc == src, (release, codec, v2, use_dict)
                    assert data == expected, (release, codec, v2, use_dict)
                    assert st["stored_order_backward_jumps"] >= 1 and st["rows"] == n
                    assert st["first_timestamp_ns"] == min(ts) * scale
                    print(f"file ok release={release} codec={codec} v2={v2} dict={use_dict} rg={n_rg} rows={n} "
                          f"unit={unit} backjumps={st['stored_order_backward_jumps']}")
    R2 = rwth_soc.R2
    ts, soc, expected = synthetic_log(rng, 3000, 1_000)
    fsoc = [float(v) for v in soc]
    # nulls and Integer.MIN_VALUE sentinel rows are dropped and counted (<= 1%)
    s2 = list(fsoc)
    s2[7] = None
    s2[900] = None
    s2[1500] = -2147483648.0
    _, _, _, (data, st) = run(build_file(ts, s2, 6, False, rng, release=R2, n_rg=3), R2)
    assert (st["dropped_null_rows"], st["dropped_sentinel_rows"], st["rows"]) == (2, 1, 2997)
    keep = sorted((t, v) for k, (t, v) in enumerate(zip(ts, soc)) if k not in (7, 900, 1500))
    assert data == bytes(v for _, v in keep)
    print("null + sentinel rows dropped and counted")
    # ... but more than 1% excludes the device
    s3 = [None if k % 50 == 0 else v for k, v in enumerate(fsoc)]
    expect_exclude(lambda: run(build_file(ts, s3, 6, True, rng, release=R2, n_rg=2), R2), "exceed")
    # exact duplicate rows dropped, conflicting duplicates exclude
    _, _, _, (data, st) = run(build_file(ts + ts[:5], fsoc + fsoc[:5], 6, False, rng, release=R2, n_rg=2), R2)
    assert st["dropped_duplicate_rows"] == 5 and data == expected
    print("exact duplicate rows dropped")
    bad = fsoc + [fsoc[0] + 1 if fsoc[0] < 100 else 99.0]
    expect_exclude(lambda: run(build_file(ts + ts[:1], bad, 6, False, rng, release=R2, n_rg=2), R2), "conflicting")
    # non-integer / out-of-range / NaN SOC excludes
    for v, word in ((55.5, "integer"), (101.0, "integer"), (-1.0, "integer"), (float("nan"), "integer")):
        s4 = list(fsoc)
        s4[100] = v
        expect_exclude(lambda: run(build_file(ts, s4, 2, True, rng, release=R2, n_rg=2), R2), word)
    # kind must be provably 'cycling' in every row group
    for kinds in ([(b"cycling", b"cycling", 0), (b"charging", b"cycling", 0)],
                  [(b"cycling", b"cycling", 0), (b"cycling", b"cycling", 3)],
                  [(b"cycling", b"cycling", 0), (None, None, 0)]):
        expect_exclude(lambda: run(build_file(ts, fsoc, 6, False, rng, release=R2, n_rg=2, kinds=kinds), R2), "kind")
    # short and constant devices excluded
    expect_exclude(lambda: run(build_file(ts[:999], fsoc[:999], 6, False, rng, release=R2), R2), "rows")
    expect_exclude(lambda: run(build_file(ts, [80.0] * len(ts), 6, False, rng, release=R2, n_rg=2), R2), "constant")
    # wrong timestamp unit or SOC type for the release is fatal
    expect_fatal(lambda: run(build_file(ts, fsoc, 6, False, rng, release=R2, ts_unit="NANOS"), R2), "unit")
    expect_fatal(lambda: run(build_file(ts, soc, 6, False, rng, release=R2, soc_type=2), R2), "state_of_charge")
    ts1, soc1, _ = synthetic_log(rng, 1500, 1)
    expect_fatal(lambda: run(build_file(ts1, soc1, 6, False, rng, ts_unit="MICROS"), rwth_soc.R1), "unit")
    # release-1 out-of-range INT64 excludes
    s5 = list(soc1)
    s5[3] = 101
    expect_exclude(lambda: run(build_file(ts1, s5, 6, False, rng), rwth_soc.R1), "integer")
    # a corrupted ZSTD frame must not decode silently (DuckDB frames carry no
    # content checksum, so damage the frame header; payload bit-rot is caught by
    # the zip member CRC32 that download.sh / zipfile verify)
    blob = bytearray(build_file(ts1, soc1, 6, False, rng, page_rows=2000, use_dict=False))
    meta, _ = minipq.read_footer(bytes(blob), len(blob))
    col = minipq.row_groups(meta)[0]["columns"]["state_of_charge"]
    magic = blob.index(b"\x28\xb5\x2f\xfd", col["data_page_offset"])
    blob[magic + 1] ^= 0xFF
    try:
        rwth_soc.decode_member(bytes(blob), "corrupt", rwth_soc.R1)
    except (minipq.ParquetError, minipq.ThriftError, rwth_soc.DataError, struct.error, IndexError):
        print("corruption rejected")
    else:
        raise AssertionError("corrupted zstd page decoded without error")


def expect_exclude(fn, word):
    try:
        fn()
    except rwth_soc.Exclude as exc:
        assert word in str(exc), exc
        print(f"excluded as expected: {exc}")
    else:
        raise AssertionError(f"expected exclusion containing {word!r}")


def expect_fatal(fn, word):
    try:
        fn()
    except rwth_soc.DataError as exc:
        assert word in str(exc), exc
        print(f"fatal as expected: {exc}")
    else:
        raise AssertionError(f"expected fatal error containing {word!r}")


if __name__ == "__main__":
    test_hybrid()
    test_files()
    print("selftest ok")
