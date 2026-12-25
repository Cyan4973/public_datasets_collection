"""Self-test of tempopq.py / tempo.py on synthetic Parquet column chunks.

An independent Thrift-compact page-header writer, RLE/bit-packed hybrid
encoder and snappy encoder build column chunks shaped like the dsgrid TEMPO
files (OPTIONAL leaves, SNAPPY, a PLAIN DICTIONARY_PAGE then
PLAIN_DICTIONARY v1 data pages whose definition levels and dictionary indices
mix RLE and bit-packed runs, a PLAIN fallback page after the dictionary
spills, and one v2 page). The test checks that:

  * DOUBLE chunks decode to the exact bit patterns, with nulls in place;
  * BYTE_ARRAY chunks decode to labels and, with as_codes, to codes that map
    back to the same labels, including labels first seen on a PLAIN page;
  * INT96 chunks decode in code mode (array('I') codes into the dictionary)
    identically to object mode, and tempo.decode_column maps time_est codes
    to the right hour indices, rejecting an off-grid or short dictionary;
  * tempo.select_l1l2 places exactly the non-null L1/L2 rows segment-major by
    (county label, household_and_vehicle_type label, hour), and rejects a
    short segment, a duplicated hour (L1/L2 or DCFC), a pad row inside a data
    segment, a time_est null on a present value row and mismatched end-use
    segment sets; lag_equal_fractions is 1.0 on a weekly-tiled series;
  * truncated or corrupted chunks raise ParquetError.
"""

import os
import random
import struct
import sys
from array import array

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import tempo  # noqa: E402
import tempopq as pq  # noqa: E402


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


def tstruct(fields):
    """fields: list of (fid, kind, value); kind in i32, bool, struct."""
    out = bytearray()
    last = 0
    for fid, kind, val in fields:
        if kind == "bool":
            t = 1 if val else 2
        else:
            t = {"i32": 5, "struct": 12}[kind]
        delta = fid - last
        if 0 < delta <= 15:
            out.append((delta << 4) | t)
        else:
            out.append(t)
            out += zz(fid)
        if kind == "i32":
            out += zz(val)
        elif kind == "struct":
            out += val
        last = fid
    out.append(0)
    return bytes(out)


def snappy_compress(raw):
    """Literal blocks plus copy-2 runs for repeated bytes (valid snappy)."""
    raw = bytes(raw)
    out = bytearray(uvarint(len(raw)))
    i = 0
    n = len(raw)
    lit_start = 0

    def flush(a, b):
        while a < b:
            ln = min(b - a, 65536)
            if ln <= 60:
                out.append((ln - 1) << 2)
            else:
                out.append(61 << 2)
                out.extend((ln - 1).to_bytes(2, "little"))
            out.extend(raw[a : a + ln])
            a += ln

    while i < n:
        # run of identical bytes of length >= 8 after one literal byte
        j = i + 1
        while j < n and raw[j] == raw[i] and j - i < 65:
            j += 1
        if j - i >= 8:
            flush(lit_start, i + 1)
            length = j - i - 1
            out.append(((length - 1) << 2) | 2)
            out.extend((1).to_bytes(2, "little"))
            i = j
            lit_start = i
        else:
            i += 1
    flush(lit_start, n)
    return bytes(out)


def rle_encode(values, bit_width):
    """Hybrid encoding: RLE for runs >= 8, bit-packed groups of 8 otherwise."""
    out = bytearray()
    bw = (bit_width + 7) // 8
    i = 0
    n = len(values)
    while i < n:
        j = i
        while j < n and values[j] == values[i]:
            j += 1
        if j - i >= 8:
            out += uvarint((j - i) << 1)
            out += values[i].to_bytes(bw, "little") if bw else b""
            i = j
            continue
        group = list(values[i : i + 8])
        group += [0] * (8 - len(group))
        out += uvarint((1 << 1) | 1)
        acc = 0
        for k, v in enumerate(group):
            acc |= v << (k * bit_width)
        out += acc.to_bytes(bit_width, "little")
        i += 8
    return bytes(out)


def page_header(ptype, unc, comp, sub_fid, sub):
    return tstruct([(1, "i32", ptype), (2, "i32", unc), (3, "i32", comp), (sub_fid, "struct", sub)])


def plain_encode(vals, kind):
    if kind == "double":
        return struct.pack(f"<{len(vals)}d", *vals)
    if kind == "bytes":
        return b"".join(struct.pack("<I", len(v)) + v for v in vals)
    if kind == "int96":
        return b"".join(vals)
    raise ValueError(kind)


def build_chunk(rows, kind, dict_limit, page_rows=37, v2_last=True):
    """rows: list of values or None. Returns (chunk bytes, info dict)."""
    # Key doubles by bit pattern so that -0.0 and 0.0 stay distinct entries.
    key = (lambda v: struct.pack("<d", v)) if kind == "double" else (lambda v: v)
    dictionary = []
    index = {}
    pos_spill = None
    for i, v in enumerate(rows):
        if v is None or key(v) in index:
            continue
        if len(dictionary) >= dict_limit:
            pos_spill = i
            break
        index[key(v)] = len(dictionary)
        dictionary.append(v)
    out = bytearray()
    unc_total = 0
    dpage = plain_encode(dictionary, kind)
    comp = snappy_compress(dpage)
    hdr = page_header(2, len(dpage), len(comp), 7, tstruct([(1, "i32", len(dictionary)), (2, "i32", 2)]))
    out += hdr + comp
    unc_total += len(hdr) + len(dpage)
    starts = list(range(0, len(rows), page_rows))
    for pi, a in enumerate(starts):
        chunk = rows[a : a + page_rows]
        defs = [0 if v is None else 1 for v in chunk]
        present = [v for v in chunk if v is not None]
        use_plain = pos_spill is not None and a + len(chunk) > pos_spill
        if use_plain:
            body = plain_encode(present, kind)
            enc = 0
        else:
            idx = [index[key(v)] for v in present]
            bw = max(1, max(idx).bit_length()) if idx else 1
            body = bytes([bw]) + rle_encode(idx, bw)
            enc = 8
        dl = rle_encode(defs, 1)
        if v2_last and pi == len(starts) - 1:
            comp = snappy_compress(body)
            sub = tstruct(
                [
                    (1, "i32", len(chunk)),
                    (2, "i32", defs.count(0)),
                    (3, "i32", len(chunk)),
                    (4, "i32", enc),
                    (5, "i32", len(dl)),
                    (6, "i32", 0),
                    (7, "bool", True),
                ]
            )
            hdr = page_header(3, len(dl) + len(body), len(dl) + len(comp), 8, sub)
            out += hdr + dl + comp
            unc_total += len(hdr) + len(dl) + len(body)
        else:
            raw = struct.pack("<I", len(dl)) + dl + body
            comp = snappy_compress(raw)
            sub = tstruct([(1, "i32", len(chunk)), (2, "i32", enc), (3, "i32", 3), (4, "i32", 3)])
            hdr = page_header(0, len(raw), len(comp), 5, sub)
            out += hdr + comp
            unc_total += len(hdr) + len(raw)
    info = {
        "type": {"double": 5, "bytes": 6, "int96": 3}[kind],
        "codec": 1,
        "num_values": len(rows),
        "uncompressed": unc_total,
        "length": len(out),
    }
    return bytes(out), info


def expect_fail(fn, what):
    try:
        fn()
    except (pq.ParquetError, SystemExit):
        return
    raise AssertionError(f"expected failure: {what}")


def main():
    rng = random.Random(20261224)
    # snappy round trip
    for raw in (b"", b"a", bytes(1000), bytes(rng.randrange(256) for _ in range(5000)) + bytes(300)):
        assert pq.snappy_decompress(snappy_compress(raw)) == raw

    # DOUBLE chunk with nulls, repeats, dictionary spill to PLAIN, v2 tail page.
    palette = [0.0] * 6 + [rng.random() * 3 for _ in range(40)] + [0.0018201093673706054, -0.0, 5e-324]
    rows = []
    for i in range(1500):
        if i % 97 < 3:
            rows.append(None)
        else:
            rows.append(palette[rng.randrange(len(palette))] if i < 1200 else rng.random())
    buf, info = build_chunk(rows, "double", dict_limit=60)
    stats = {}
    defs, vals = pq.decode_chunk(buf, info, 1, stats)
    assert stats.get("encoding_0", 0) >= 1 and stats.get("encoding_8", 0) >= 1, stats
    assert stats.get("page_type_3") == 1, stats
    want = [v for v in rows if v is not None]
    assert list(defs) == [0 if v is None else 1 for v in rows]
    assert array("d", want).tobytes() == vals.tobytes(), "DOUBLE bit patterns differ"
    expect_fail(lambda: pq.decode_chunk(buf[:-3], dict(info, length=len(buf) - 3), 1), "truncated chunk")
    bad = bytearray(buf)
    bad[len(bad) // 2] ^= 0xFF
    try:
        d2, v2 = pq.decode_chunk(bytes(bad), info, 1)
        assert v2.tobytes() != vals.tobytes() or list(d2) != list(defs), "corruption undetected"
    except pq.ParquetError:
        pass

    # BYTE_ARRAY chunk, labels and codes (PLAIN page introduces a new label).
    labs = [b"electricity_ev_l1l2", b"electricity_ev_dcfc"]
    srows = [labs[(i // 3) % 2] for i in range(400)] + [b"late_label"] * 20 + [labs[0]] * 30
    buf, info = build_chunk(srows, "bytes", dict_limit=2, page_rows=50)
    defs, svals = pq.decode_chunk(buf, info, 1)
    assert svals == srows
    defs, codes, labels = pq.decode_chunk(buf, info, 1, as_codes=True)
    assert [labels[c] for c in codes] == srows and labels[:2] == labs and b"late_label" in labels

    # INT96 time_est chunk in code mode: the 8,784-hour grid as a shuffled
    # dictionary, rows with nulls (pad rows), a v2 tail page.
    H = tempo.HOURS
    hours = list(range(H))
    rng.shuffle(hours)

    def i96(sec):
        days, rem = divmod(sec, 86400)
        return struct.pack("<qi", rem * 10**9, days + 2440588)

    grid = [i96(tempo.T0_UTC + 3600 * h) for h in hours]
    trows = list(grid) + [None if i % 11 == 0 else grid[rng.randrange(H)] for i in range(3000)]
    buf, info = build_chunk(trows, "int96", dict_limit=H, page_rows=1500)
    defs, codes, labels = pq.decode_chunk(buf, info, 1, as_codes=True)
    assert isinstance(codes, array) and codes.typecode == "I"
    assert list(defs) == [0 if v is None else 1 for v in trows]
    assert [labels[c] for c in codes] == [v for v in trows if v is not None]
    defs2, objs = pq.decode_chunk(buf, info, 1)
    assert objs == [labels[c] for c in codes]
    plan = {"XX": {"time_est": {"length": len(buf), "codec": 1, "num_values": len(trows), "uncompressed": info["uncompressed"]}}}
    tdefs, tcodes, thours = tempo.decode_column("XX", "time_est", buf, plan)
    want_h = [hours[grid.index(v)] for v in trows if v is not None]
    assert [thours[c] for c in tcodes] == want_h, "INT96 code -> hour mapping"
    # off-grid instant in the dictionary, and a grid one hour short, are fatal
    bad_grid = list(grid)
    bad_grid[5] = i96(tempo.T0_UTC - 3600)
    buf2, info2 = build_chunk(bad_grid, "int96", dict_limit=H, page_rows=4000)
    plan2 = {"XX": {"time_est": dict(plan["XX"]["time_est"], length=len(buf2), num_values=H, uncompressed=info2["uncompressed"])}}
    expect_fail(lambda: tempo.decode_column("XX", "time_est", buf2, plan2), "shifted time grid")
    buf3, info3 = build_chunk(grid[:-1], "int96", dict_limit=H, page_rows=4000)
    plan3 = {"XX": {"time_est": dict(plan["XX"]["time_est"], length=len(buf3), num_values=H - 1, uncompressed=info3["uncompressed"])}}
    expect_fail(lambda: tempo.decode_column("XX", "time_est", buf3, plan3), "short time grid")

    # select_l1l2: 3 data segments x 2 end uses x HOURS rows, 2 pad segments,
    # interleaved in a shuffled stored order; segment codes deliberately not in
    # label order so the label-based segment ranking is exercised.
    tl = [i96(tempo.T0_UTC + 3600 * h) for h in hours]  # code k -> hour hours[k]
    t_hours = array("H", hours)
    code_of_hour = {h: k for k, h in enumerate(hours)}
    c_labels = [b"G0002", b"G0001"]
    h_labels = [b"seg_c", b"seg_a", b"seg_b", b"x", b"y"]
    recs = []  # (end_use 0=L1L2/1=DCFC, county code, hvt code, hour, value)
    truth = {}
    for c in (0, 1):
        for hc in ((0, 1) if c == 0 else (2,)):
            for e in (0, 1):
                for t in range(H):
                    v = rng.choice([0.0, 0.0, 0.5, rng.random()])
                    recs.append((e, c, hc, t, v))
                    if e == 0:
                        truth[(c_labels[c], h_labels[hc], t)] = v
    for hc in (3, 4):
        for e in (0, 1):
            recs.append((e, 0, hc, None, None))
    rng.shuffle(recs)
    e_labels = [b"electricity_ev_dcfc", b"electricity_ev_l1l2"]  # L1/L2 is code 1 here

    def run(rs):
        e_codes = array("I", [1 - r[0] for r in rs])
        c_codes = array("I", [r[1] for r in rs])
        h_codes = array("I", [r[2] for r in rs])
        tdefs = bytearray(0 if r[3] is None else 1 for r in rs)
        t_codes = array("I", [code_of_hour[r[3]] for r in rs if r[3] is not None])
        vdefs = bytearray(0 if r[4] is None else 1 for r in rs)
        vals = array("d", [r[4] for r in rs if r[4] is not None])
        return tempo.select_l1l2(
            "XX", e_codes, e_labels, c_codes, c_labels, h_codes, h_labels, tdefs, t_codes, t_hours, vdefs, vals
        )

    out, rep = run(recs)
    want = array("d", [truth[k] for k in sorted(truth)])
    assert out.tobytes() == want.tobytes() and rep["segments"] == 3 and rep["pad_segments"] == 2
    lags = tempo.lag_equal_fractions(out)
    assert 0 <= lags["lag168_equal_fraction"] <= 1
    tiled = array("d", [float((i % H) % 168 // 7) for i in range(2 * H)])
    assert tempo.lag_equal_fractions(tiled)["lag168_equal_fraction"] == 1.0
    # a short segment
    short = list(recs)
    k = next(i for i, r in enumerate(short) if r[0] == 0 and r[2] == 1)
    del short[k]
    expect_fail(lambda: run(short), "short segment")
    # a duplicated hour replacing another hour in a segment
    dup = list(recs)
    k = next(i for i, r in enumerate(dup) if r[0] == 0 and r[2] == 1 and r[3] == 7)
    dup[k] = (0, dup[k][1], 1, 8, 0.25)
    expect_fail(lambda: run(dup), "duplicate hour")
    # same for DCFC
    dup = list(recs)
    k = next(i for i, r in enumerate(dup) if r[0] == 1 and r[2] == 1 and r[3] == 7)
    dup[k] = (1, dup[k][1], 1, 8, 0.25)
    expect_fail(lambda: run(dup), "duplicate DCFC hour")
    # a pad row inside a data segment
    mixed = recs + [(0, 0, 1, None, None)]
    expect_fail(lambda: run(mixed), "pad row in data segment")
    # time_est null where value is present
    tnull = list(recs)
    k = next(i for i, r in enumerate(tnull) if r[3] is not None)
    e, c, hc, t, v = tnull[k]

    def run_tnull():
        rs = tnull
        e_codes = array("I", [1 - r[0] for r in rs])
        c_codes = array("I", [r[1] for r in rs])
        h_codes = array("I", [r[2] for r in rs])
        tdefs = bytearray(0 if (r[3] is None or i == k) else 1 for i, r in enumerate(rs))
        t_codes = array("I", [code_of_hour[r[3]] for i, r in enumerate(rs) if r[3] is not None and i != k])
        vdefs = bytearray(0 if r[4] is None else 1 for r in rs)
        vals = array("d", [r[4] for r in rs if r[4] is not None])
        return tempo.select_l1l2(
            "XX", e_codes, e_labels, c_codes, c_labels, h_codes, h_labels, tdefs, t_codes, t_hours, vdefs, vals
        )

    expect_fail(run_tnull, "time_est/value definition levels differ")
    # DCFC segment without L1/L2 counterpart
    extra = recs + [(1, 1, 4, t, 0.0) for t in range(H)]
    expect_fail(lambda: run(extra), "end-use segment sets differ")
    print("selftest_ok")


if __name__ == "__main__":
    main()
