"""Verify: independently re-derive every sample and check index + manifest.

Reader B does not use zipfile: it seeks to each pinned local header, raw-
inflates the deflate stream with zlib and checks the pinned CRC32 and sizes.
Parser B is written separately from parser A: it splits bytes lines, keys
rows by (index, data_type) and additionally checks, for every CT minute and
channel, that CT == C1 + C2 + C3 + C4 (DAMSystem total of the 4 beams).
Then it applies the same channel rule (>= MIN_NONZERO_MINUTES non-zero
minutes), byte-compares every sample, recomputes every index field and the
degeneracy rules, and checks manifest sample_count / total_size_bytes.
"""
import calendar
import hashlib
import json
import os
import struct
import sys
import tomllib
import zlib

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import dam_pins as P  # noqa: E402

DATA_ROOT = os.environ["DATA_ROOT"]
ZIP = os.path.join(os.environ["DOWNLOAD_DIR"], P.ZIP_NAME)
SERIES_DIR = os.path.join(os.environ["SAMPLES_DIR"], P.SERIES_ID)
INDEX = os.path.join(os.environ["INDEX_DIR"], "samples.jsonl")
MANIFEST = os.path.join(os.environ["RECIPE_DIR"], "manifest.toml")


def fail(msg):
    sys.exit("VERIFY FAIL: " + msg)


def read_member_b(fh, short):
    crc, csize, usize, off = P.MEMBERS[short]
    fh.seek(off)
    hdr = fh.read(30)
    if hdr[:4] != b"PK\x03\x04":
        fail("no local header for " + short)
    method = struct.unpack("<H", hdr[8:10])[0]
    nlen, elen = struct.unpack("<HH", hdr[26:30])
    name = fh.read(nlen).decode("utf-8")
    if name != P.member_name(short) or method != 8:
        fail("local header mismatch for " + short)
    fh.seek(off + 30 + nlen + elen)
    comp = fh.read(csize)
    d = zlib.decompressobj(-15)
    out = d.decompress(comp) + d.flush()
    if not d.eof or d.unused_data or len(out) != usize or (zlib.crc32(out) & 0xFFFFFFFF) != crc:
        fail("inflate/CRC mismatch for " + short)
    return out


def ts_minutes(date_b, time_b):
    day, mon, yy = date_b.split(b" ")
    hh, mm, ss = time_b.split(b":")
    if ss != b"00":
        fail("seconds not zero: %r" % time_b)
    t = (2000 + int(yy), P.MONTHS[mon.decode()], int(day), int(hh), int(mm), 0, 0, 0, 0)
    return calendar.timegm(t) // 60


UNCHECKED_FIRST = []  # (monitor_no, index) of leading CT minutes without C1-C4


def parse_b(data, mon_no):
    by_key = {}
    order = []
    for raw in data.splitlines():
        if not raw:
            continue
        cols = raw.split(b"\t")
        if len(cols) != P.N_FIELDS:
            fail("monitor %d: line with %d fields" % (mon_no, len(cols)))
        if cols[P.F_MONITOR] != str(mon_no).encode():
            fail("monitor %d: monitor field %r" % (mon_no, cols[P.F_MONITOR]))
        t = cols[P.F_TYPE]
        if t not in (b"CT", b"C1", b"C2", b"C3", b"C4"):
            if t not in (b"CBOE", b"Ct"):
                fail("monitor %d: data type %r" % (mon_no, t))
            continue
        if cols[P.F_STATUS] != b"1":
            fail("monitor %d: %r row status %r" % (mon_no, t, cols[P.F_STATUS]))
        key = (int(cols[P.F_INDEX]), t)
        if key in by_key:
            fail("monitor %d: duplicate row %r" % (mon_no, key))
        vals = [int(x) for x in cols[P.F_CH0:P.F_CH0 + P.N_CHANNELS]]
        by_key[key] = (ts_minutes(cols[P.F_DATE], cols[P.F_TIME]), vals)
        if t == b"CT":
            order.append(key[0])
    if order != sorted(order):
        fail("monitor %d: CT rows out of index order" % mon_no)
    mins, cols_out = [], [bytearray() for _ in range(P.N_CHANNELS)]
    for pos, idx in enumerate(order):
        m, ct = by_key[(idx, b"CT")]
        beams = [by_key.get((idx, b"C%d" % k)) for k in range(1, 5)]
        check_sum = True
        if all(b is None for b in beams) and pos == 0:
            # The w1118 files open mid-record: their first CT minute carries
            # no C1-C4 rows. Only the very first CT minute of a file may lack
            # all four; it is then not cross-checked (recorded, not fatal).
            UNCHECKED_FIRST.append((mon_no, idx))
            check_sum = False
        elif any(b is None for b in beams):
            fail("monitor %d: index %d lacks a C1-C4 row" % (mon_no, idx))
        for c in range(P.N_CHANNELS):
            if check_sum and ct[c] != sum(b[1][c] for b in beams):
                fail("monitor %d index %d ch%d: CT != C1+C2+C3+C4" % (mon_no, idx, c + 1))
            if not 0 <= ct[c] <= P.MAX_VALUE:
                fail("monitor %d index %d ch%d: value %d out of uint8" % (mon_no, idx, c + 1, ct[c]))
            cols_out[c].append(ct[c])
        if mins and m <= mins[-1]:
            fail("monitor %d: timestamps not increasing at index %d" % (mon_no, idx))
        mins.append(m)
    gaps = [b - a for a, b in zip(mins, mins[1:]) if b - a != 1]
    return [bytes(c) for c in cols_out], len(gaps), sum(g - 1 for g in gaps)


def main():
    with open(INDEX) as f:
        index = [json.loads(line) for line in f if line.strip()]
    by_path = {r["sample_path"]: r for r in index}
    if len(by_path) != len(index):
        fail("duplicate sample_path in index")
    expected = {}
    seen_digests = set()
    dropped = 0
    with open(ZIP, "rb") as fh:
        fh.seek(0, 2)
        if fh.tell() != P.ZIP_SIZE:
            fail("zip size")
        info_txt = read_member_b(fh, P.MONITOR_INFO).decode("utf-8-sig").splitlines()
        info = {}
        for line in info_txt[1:]:
            if line.strip():
                parts = line.split(",")
                info[parts[0]] = parts
        for mon in P.MONITORS:
            chans, ngaps, nmiss = parse_b(read_member_b(fh, mon + ".txt"), P.monitor_number(mon))
            for c, s in enumerate(chans, 1):
                if sum(1 for v in s if v) < P.MIN_NONZERO_MINUTES:
                    dropped += 1
                    continue
                rel = os.path.join("samples", P.DATASET_ID, P.SERIES_ID, P.sample_name(mon, c))
                expected[rel] = (s, mon, c, ngaps, nmiss, info[mon])
    if set(expected) != set(by_path):
        fail("index/sample set mismatch: missing=%d extra=%d" % (
            len(set(expected) - set(by_path)), len(set(by_path) - set(expected))))
    on_disk = sorted(os.listdir(SERIES_DIR))
    if on_disk != sorted(os.path.basename(p) for p in expected):
        fail("sample directory holds unexpected files")
    total = 0
    for rel, (s, mon, c, ngaps, nmiss, meta) in expected.items():
        r = by_path[rel]
        with open(os.path.join(DATA_ROOT, rel), "rb") as f:
            disk = f.read()
        if disk != s:
            fail("byte mismatch " + rel)
        if len(set(s)) < P.MIN_DISTINCT_VALUES or len(s) < 1000:
            fail("degenerate sample " + rel)
        dig = hashlib.sha256(s).hexdigest()
        if dig in seen_digests:
            fail("duplicate sample " + rel)
        seen_digests.add(dig)
        checks = {
            "dataset_id": P.DATASET_ID, "series_id": P.SERIES_ID, "numeric_kind": "uint",
            "bit_width": 8, "endianness": "little", "element_size_bytes": 1,
            "sample_size_bytes": len(s), "value_count": len(s), "monitor_id": mon, "channel": c,
            "genotype": meta[1], "age": meta[2], "sex": meta[3],
            "gap_count": ngaps, "missing_minutes": nmiss, "min": min(s), "max": max(s),
            "distinct_values": len(set(s)), "zero_fraction": round(s.count(0) / len(s), 6), "sha256": dig,
        }
        for k, v in checks.items():
            if r.get(k) != v:
                fail("index field %s of %s: %r != %r" % (k, rel, r.get(k), v))
        total += len(s)
    with open(MANIFEST, "rb") as f:
        man = tomllib.load(f)
    prim = [s for s in man["series"] if s.get("role") == "primary"]
    if len(prim) != 1 or prim[0]["id"] != P.SERIES_ID:
        fail("manifest primary series")
    if prim[0]["sample_count"] != len(expected) or prim[0]["total_size_bytes"] != total:
        fail("manifest totals %d/%d != realized %d/%d" % (
            prim[0]["sample_count"], prim[0]["total_size_bytes"], len(expected), total))
    print("leading CT minutes without C1-C4 rows (not cross-checked): %d %s" % (
        len(UNCHECKED_FIRST), UNCHECKED_FIRST))
    print("verify ok: samples=%d bytes=%d dropped_channels=%d" % (len(expected), total, dropped))


if __name__ == "__main__":
    main()
