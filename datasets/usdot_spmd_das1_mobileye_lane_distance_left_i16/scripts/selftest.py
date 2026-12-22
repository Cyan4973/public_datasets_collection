"""Self-test of the nested-zip stream reader, the build derivation and the
independent verify derivation on a synthetic SPMD-like DataLane member.

Usage: selftest.py WORK_DIR
"""
import array
import io
import os
import random
import struct
import sys
import zipfile
import zlib

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import build  # noqa: E402
import pins  # noqa: E402
import spmdzip  # noqa: E402
import verify  # noqa: E402


def fmt(k, rng):
    x = k / 256
    if k != 0 and abs(k) < 3 and rng.random() < 0.5:
        return repr_e(x)
    s = f"{x:.6f}".rstrip("0").rstrip(".")
    return s if s not in ("", "-") else "0"


def repr_e(x):
    # Java-style scientific print used by the source for small magnitudes, e.g. 3.90625E-3
    m, e = f"{x:.10E}".split("E")
    m = m.rstrip("0").rstrip(".")
    return f"{m}E{int(e)}"


def make_trip(rng, n, hold=0.1):
    vals, v = [], rng.randint(-600, 600)
    for _ in range(n):
        if rng.random() < hold:
            vals.append(pins.HOLD_CODE)
            continue
        v += rng.randint(-6, 6)
        if v < -900:
            v += 900
        if v > 900:
            v -= 900
        vals.append(max(pins.NOMINAL_MIN, min(pins.NOMINAL_MAX, v)))
    return vals


def main():
    work = sys.argv[1]
    os.makedirs(work, exist_ok=True)
    rng = random.Random(20261221)
    trips = {
        (10207, 106): make_trip(rng, 1500),
        (10205, 235): make_trip(rng, 500),                       # short -> dropped
        (10204, 446): [pins.HOLD_CODE] * 1000 + make_trip(rng, 200),   # hold >= 80 % -> dropped
        (10107, 72): make_trip(rng, 1200),                       # conflicting dup time -> dropped
        (10205, 191): make_trip(rng, 1100),                      # one missing value
        (10205, 200): make_trip(rng, 1200),
        (10205, 7): [5, 6] * 600,                                # < 64 distinct -> dropped
    }
    trips[(10205, 191)][17] = 1                                  # small value -> E notation
    trips[(10205, 191)][18] = -2
    trips[(10205, 191)][19] = 0
    rows = []
    for (dev, trip), vals in trips.items():
        for i, k in enumerate(vals):
            left = fmt(k, rng)
            if (dev, trip) == (10205, 191) and i == 500:
                left = ""
            rows.append([(dev, trip), i * 10, f"{dev},{trip},{i * 10},{left},1.5,-0.003,2,{i % 4}"])
    rows.append([(10107, 72), 100, "10107,72,100,-0.5,1.5,-0.003,2,0"])      # conflicting duplicate
    for j in (3, 300, 1499):                                                  # exact duplicates
        rows.append([(10207, 106), j * 10, rows[j][2]])
    # Out-of-order chunks within a trip, interleaved across trips.
    chunks = []
    by = {}
    for r in rows:
        by.setdefault(r[0], []).append(r)
    for key, rs in by.items():
        for s in range(0, len(rs), 97):
            chunks.append(rs[s:s + 97])
    rng.shuffle(chunks)
    text = "\ufeff" + pins.CSV_HEADER + "\r\n" + "".join(r[2] + "\r\n" for c in chunks for r in c)
    csv = text.encode("utf-8")
    zb = io.BytesIO()
    with zipfile.ZipFile(zb, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr(pins.INNER_NAME, csv)
    inner = zb.getvalue()
    co = zlib.compressobj(6, zlib.DEFLATED, -15)
    comp = co.compress(inner) + co.flush()
    name = pins.LANE_NAME.encode()
    extra = struct.pack("<HH", 0x5455, 5) + b"\x07abcd"
    member = (struct.pack("<IHHHHHIIIHH", 0x04034B50, 20, 8, 8, 0, 0, 0, 0, 0, len(name), len(extra))
              + name + extra + comp
              + struct.pack("<IIII", 0x08074B50, zlib.crc32(inner), len(comp), len(inner)))
    path = os.path.join(work, "synthetic_member.bin")
    with open(path, "wb") as fh:
        fh.write(member)
    spec = {"outer_name": pins.LANE_NAME, "outer_csize": len(comp), "outer_usize": len(inner),
            "outer_crc": zlib.crc32(inner), "outer_dd": True, "inner_name": pins.INNER_NAME,
            "inner_usize": len(csv), "inner_crc": zlib.crc32(csv)}

    # Small read blocks exercise header buffering across chunk boundaries.
    spmdzip.READ_BLOCK = 777
    records, stats = build.derive(spmdzip.iter_lines(path, spec))
    got = {(d, t): list(c) for d, t, c, _i in records}
    want = {k: v for k, v in trips.items() if k in ((10207, 106), (10205, 200))}
    w191 = list(trips[(10205, 191)])
    del w191[500]
    want[(10205, 191)] = w191
    assert got == want, ("build mismatch", sorted(got), sorted(want))
    assert stats["rows_exact_duplicate_dropped"] == 3, stats
    assert stats["rows_missing_left"] == 1, stats
    assert stats["trips_dropped_conflicting_duplicate_time"] == 1, stats
    assert stats["trips_dropped_short"] == 1 and stats["trips_dropped_hold"] == 1, stats
    assert stats["trips_dropped_low_distinct"] == 1, stats

    vt, vst = verify.rederive(spmdzip.iter_lines(path, spec))
    vgot = {k: v for k, v in vt.items() if v is not None and verify.keep(v)}
    assert vgot == want, "verify mismatch"
    for k, v in vst.items():
        assert stats.get(k, 0) == v, (k, stats.get(k), v)

    # Corruption must be detected (flip one byte inside the deflate data).
    bad = bytearray(member)
    bad[len(member) // 2] ^= 0xFF
    bpath = os.path.join(work, "synthetic_bad.bin")
    with open(bpath, "wb") as fh:
        fh.write(bad)
    try:
        for _ in spmdzip.iter_csv_bytes(bpath, spec):
            pass
        raise AssertionError("corruption not detected")
    except (spmdzip.ZipError, zlib.error):
        pass

    # Lattice arithmetic: float path (build) and exact path (verify) agree.
    for k in list(range(-2559, 2560)) + [2621, -2621, 2600]:
        for s in (fmt(k, rng), repr_e(k / 256)):
            x = float(s)
            kb = round(x * 256)
            assert abs(kb / 256 - x) < pins.LATTICE_TOL and kb == k, (k, s)
            assert verify.code_of(s.encode()) == k, (k, s)
    assert verify.code_of(b"10.238281") == 2621 and round(float("10.238281") * 256) == 2621
    assert verify.code_of(b"0.001") is None and verify.code_of(b"-1.1445") is None
    os.remove(path)
    os.remove(bpath)
    a = array.array("h", [1])
    assert a.itemsize == 2
    print("selftest OK: nested-zip reader, build and verify derivations agree on synthetic member")


if __name__ == "__main__":
    main()
