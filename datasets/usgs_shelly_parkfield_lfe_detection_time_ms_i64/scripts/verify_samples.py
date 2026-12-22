#!/usr/bin/env python3
"""Independent verifier for usgs_shelly_parkfield_lfe_detection_time_ms_i64.

Re-derives every family sample from the local CSV with a separate
implementation (bytes-level field split, Hinnant days-from-civil arithmetic,
struct packing) and checks byte equality, every index field, the 50 ms lattice,
the date range, the skip list, pinned download size/MD5, manifest totals,
acceptance floors and degeneracy.
"""
import argparse
import hashlib
import json
import os
import struct
import sys
import tomllib

DATASET_ID = "usgs_shelly_parkfield_lfe_detection_time_ms_i64"
SERIES_ID = "lfe_detection_time_ms_i64"
CSV_NAME = "LFEcat_Apr2001-Apr2024.csv"
CSV_SIZE = 129028547
CSV_MD5 = "ab7c20aa07c8cb4b51c1d3991688de0c"
HEADER = b"year,month,day,s_of_day,hr,min,sec,ccsum,meancc,med_cc,seqday,ID,latitude,longitude,depth,n_chan"
MIN_FAMILY_VALUES = 1000

failures = []


def fail(msg):
    failures.append(msg)
    print("FAIL:", msg)


def days_from_civil(y, m, d):
    y -= m <= 2
    era = (y if y >= 0 else y - 399) // 400
    yoe = y - era * 400
    doy = (153 * (m + (-3 if m > 2 else 9)) + 2) // 5 + d - 1
    doe = yoe * 365 + yoe // 4 - yoe // 100 + doy
    return era * 146097 + doe - 719468


def hundredths(b):
    """bytes like b'43019.35', b'7', b'1.6' -> integer hundredths."""
    if b"." in b:
        whole, frac = b.split(b".", 1)
    else:
        whole, frac = b, b""
    frac = frac.rstrip(b"0") if len(frac) > 2 else frac
    if not whole or not whole.isdigit() or (frac and not frac.isdigit()) or len(frac) > 2:
        raise ValueError(b)
    return int(whole) * 100 + (int(frac.ljust(2, b"0")) if frac else 0)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--manifest", required=True)
    ap.add_argument("--download-dir", required=True)
    ap.add_argument("--data-root", required=True)
    a = ap.parse_args()
    root = a.data_root
    csv_path = os.path.join(a.download_dir, CSV_NAME)

    # Pinned payload.
    if os.path.getsize(csv_path) != CSV_SIZE:
        fail(f"CSV size {os.path.getsize(csv_path)} != {CSV_SIZE}")
    h = hashlib.md5()
    with open(csv_path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 22), b""):
            h.update(chunk)
    if h.hexdigest() != CSV_MD5:
        fail(f"CSV MD5 {h.hexdigest()} != {CSV_MD5}")

    lo = days_from_civil(2001, 4, 1) * 86400000
    hi = (days_from_civil(2024, 4, 30) + 1) * 86400000
    fams = {}
    with open(csv_path, "rb") as f:
        data = f.read()
    lines = data.split(b"\n")
    if lines[0].rstrip(b"\r") != HEADER:
        fail("header mismatch")
    if lines[-1] == b"":
        lines.pop()
    for n, raw in enumerate(lines[1:], start=2):
        c = raw.rstrip(b"\r").split(b",")
        if len(c) != 16:
            fail(f"row {n}: {len(c)} fields")
            break
        y, mo, d = int(c[0]), int(c[1]), int(c[2])
        sod = hundredths(c[3])
        if sod % 5:
            fail(f"row {n}: s_of_day off lattice {c[3]!r}")
        if int(c[4]) * 360000 + int(c[5]) * 6000 + hundredths(c[6]) != sod:
            fail(f"row {n}: hr/min/sec disagree with s_of_day")
        t = days_from_civil(y, mo, d) * 86400000 + sod * 10
        if not lo <= t < hi:
            fail(f"row {n}: time {t} out of range")
        fams.setdefault(c[11].decode("ascii"), []).append(t)
        if len(failures) > 20:
            break
    del data, lines

    kept = {k: v for k, v in fams.items() if len(v) >= MIN_FAMILY_VALUES}
    skipped = sorted(k for k, v in fams.items() if len(v) < MIN_FAMILY_VALUES)

    stats = json.load(open(os.path.join(root, "filtered", DATASET_ID, "build_stats.json")))
    if sorted(s["family_id"] for s in stats["families_skipped_below_floor"]) != skipped:
        fail("skip list mismatch")
    if stats["csv_rows"] != sum(len(v) for v in fams.values()):
        fail("csv_rows mismatch")

    idx_path = os.path.join(root, "index", DATASET_ID, "samples.jsonl")
    rows = [json.loads(l) for l in open(idx_path)]
    by_fam = {r["family_id"]: r for r in rows}
    if sorted(by_fam) != sorted(kept) or len(rows) != len(kept):
        fail(f"index families {len(by_fam)} != expected {len(kept)}")
    sample_dir = os.path.join(root, "samples", DATASET_ID, SERIES_ID)
    on_disk = sorted(x for x in os.listdir(sample_dir) if x.endswith(".bin"))
    if on_disk != sorted(f"{k}.bin" for k in kept):
        fail("sample files on disk do not match kept families")

    total_bytes = 0
    counts = []
    for fam in sorted(kept):
        vals = kept[fam]
        blob = struct.pack(f"<{len(vals)}q", *vals)
        r = by_fam.get(fam)
        if r is None:
            continue
        p = os.path.join(root, r["sample_path"])
        got = open(p, "rb").read()
        if got != blob:
            fail(f"{fam}: sample bytes differ from re-derivation")
        expect = {
            "dataset_id": DATASET_ID, "series_id": SERIES_ID,
            "sample_path": f"samples/{DATASET_ID}/{SERIES_ID}/{fam}.bin",
            "numeric_kind": "int", "bit_width": 64, "endianness": "little",
            "element_size_bytes": 8, "sample_size_bytes": len(blob),
            "value_count": len(vals), "min": min(vals), "max": max(vals),
            "distinct_values": len(set(vals)),
            "order_inversions": sum(1 for i in range(1, len(vals)) if vals[i] < vals[i - 1]),
            "equal_neighbors": sum(1 for i in range(1, len(vals)) if vals[i] == vals[i - 1]),
            "sha256": hashlib.sha256(blob).hexdigest(),
        }
        for k, v in expect.items():
            if r.get(k) != v:
                fail(f"{fam}: index {k}={r.get(k)!r} expected {v!r}")
        if any(v % 50 for v in vals):
            fail(f"{fam}: value off 50 ms lattice")
        if len(set(vals)) < 2:
            fail(f"{fam}: constant series")
        if len(set(vals)) < 0.9 * len(vals):
            fail(f"{fam}: degenerate, only {len(set(vals))} distinct of {len(vals)}")
        total_bytes += len(blob)
        counts.append(len(vals))

    counts.sort()
    total_values = sum(counts)
    median = counts[len(counts) // 2] if counts else 0
    if not (total_values >= 10000 or total_bytes >= 100000):
        fail("aggregate floor not met")
    if median < 1000:
        fail(f"median sample {median} < 1000 values")

    man = tomllib.load(open(a.manifest, "rb"))
    prim = [s for s in man["series"] if s.get("role") == "primary"]
    if len(prim) != 1 or prim[0]["id"] != SERIES_ID:
        fail("manifest must declare exactly the one primary series")
    else:
        s = prim[0]
        if s["sample_count"] != len(counts):
            fail(f"manifest sample_count {s['sample_count']} != {len(counts)}")
        if s["total_size_bytes"] != total_bytes:
            fail(f"manifest total_size_bytes {s['total_size_bytes']} != {total_bytes}")

    print(json.dumps({"families_checked": len(counts), "families_skipped": skipped,
                      "total_values": total_values, "total_bytes": total_bytes,
                      "median_values": median, "min_values": counts[0] if counts else 0,
                      "max_values": counts[-1] if counts else 0}, sort_keys=True))
    if failures:
        sys.exit(f"verify FAILED with {len(failures)} problem(s)")
    print("verify OK")


if __name__ == "__main__":
    main()
