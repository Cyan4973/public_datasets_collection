#!/usr/bin/env python3
"""Independent verification for nasa_pds_maven_ngims_l1b_neutral_counts_u32.

Re-parses every pinned source CSV with a different code path (csv module,
columns looked up by header name, struct.pack per file), re-applies the same
row/file policy as scripts/ngims.py, byte-compares each sample, and checks the
index rows, ingest stats and manifest totals.  Rejects constant or degenerate
samples.
"""
import argparse
import csv
import hashlib
import io
import json
import re
import struct
import sys
from pathlib import Path

DATASET_ID = "nasa_pds_maven_ngims_l1b_neutral_counts_u32"
SERIES_ID = "ngims_l1b_neutral_counts_u32"
EXPECTED_COLUMNS = 36
U32_MAX = 2 ** 32 - 1
MAX_BLANK_FRACTION = 0.01
MAX_EXCLUDED_FRACTION = 0.10
MIN_VALUES = 1000
MIN_DISTINCT = 100
MAX_PERIAPSIS_ALT_KM = 500.0


def fail(msg):
    print(f"VERIFY FAIL: {msg}", file=sys.stderr)
    sys.exit(1)


def read_tsv(path):
    with open(path, encoding="utf-8") as fh:
        rd = csv.DictReader(fh, delimiter="\t")
        return [dict(r) for r in rd]


def parse_source(path, row):
    """Return ('ok', values, info) or ('excluded', reason, None)."""
    raw = path.read_bytes()
    text = raw.decode("ascii")
    rd = csv.reader(io.StringIO(text, newline=""))
    header = next(rd)
    if len(header) != EXPECTED_COLUMNS or len(set(header)) != EXPECTED_COLUMNS:
        fail(f"{row['file']}: header has {len(header)} columns")
    hlen = len(text.split("\r\n", 1)[0]) + 2
    if hlen != int(row["header_bytes"]):
        fail(f"{row['file']}: header length {hlen} != label {row['header_bytes']}")
    col = {name: i for i, name in enumerate(header)}
    for need in ("counts", "focus_mode", "multiplier", "filament", "tid", "orbit", "alt_iau"):
        if need not in col:
            fail(f"{row['file']}: no column {need}")
    c_i, m_i, mul_i, fil_i = col["counts"], col["focus_mode"], col["multiplier"], col["filament"]
    values = []
    nrec = blank = 0
    violations = 0
    modes = {}
    tids, orbits = set(), set()
    alts = []
    for rec in rd:
        nrec += 1
        if len(rec) != EXPECTED_COLUMNS:
            fail(f"{row['file']}: record {nrec} has {len(rec)} fields")
        tids.add(rec[col["tid"]])
        orbits.add(int(rec[col["orbit"]]))
        if rec[col["alt_iau"]].strip() != "":
            alts.append(float(rec[col["alt_iau"]]))
        mode = rec[m_i]
        modes[mode] = modes.get(mode, 0) + 1
        if mode not in ("csn", "osnb") or rec[mul_i].strip() != "2" or rec[fil_i].strip() != "2":
            violations += 1
        s = rec[c_i]
        if s == "":
            blank += 1
            continue
        if not s.isdigit() or not s.isascii():
            fail(f"{row['file']}: record {nrec} COUNTS {s!r} not a non-negative integer")
        v = int(s, 10)
        if v > U32_MAX:
            fail(f"{row['file']}: record {nrec} COUNTS {v} > uint32")
        values.append(v)
    if nrec != int(row["records"]):
        fail(f"{row['file']}: {nrec} records != label {row['records']}")
    if tids != {row["tid"]}:
        fail(f"{row['file']}: TID column {sorted(tids)[:5]} != file-name TID {row['tid']}")
    if not alts or min(alts) >= MAX_PERIAPSIS_ALT_KM:
        fail(f"{row['file']}: not a periapsis pass (min alt_iau {min(alts) if alts else None} km)")
    if violations:
        return "excluded", f"{violations} rows outside csn|osnb/multiplier 2/filament 2", None
    if blank > MAX_BLANK_FRACTION * nrec:
        fail(f"{row['file']}: {blank} blank COUNTS rows")
    return "ok", values, {"records": nrec, "blank": blank, "modes": modes, "orbits": sorted(orbits),
                          "min_alt_km": round(min(alts), 3), "sha256": hashlib.sha256(raw).hexdigest()}


def manifest_counts(path):
    text = Path(path).read_text()
    blocks = text.split("[[series]]")[1:]
    for b in blocks:
        if re.search(rf'^id\s*=\s*"{SERIES_ID}"', b, re.M):
            sc = int(re.search(r"^sample_count\s*=\s*(\d+)", b, re.M).group(1))
            tb = int(re.search(r"^total_size_bytes\s*=\s*(\d+)", b, re.M).group(1))
            return sc, tb
    fail("series not found in manifest")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--inventory", required=True)
    ap.add_argument("--data-root", required=True)
    ap.add_argument("--manifest", required=True)
    a = ap.parse_args()
    root = Path(a.data_root)
    rows = read_tsv(a.inventory)
    dl = root / "downloads" / DATASET_ID / "csv"
    sdir = root / "samples" / DATASET_ID / SERIES_ID
    idx_path = root / "index" / DATASET_ID / "samples.jsonl"
    stats_path = root / "filtered" / DATASET_ID / "ingest_stats.json"
    index = {}
    for ln in idx_path.read_text().splitlines():
        r = json.loads(ln)
        index[r["source_file"]] = r
    stats = json.loads(stats_path.read_text())
    excluded_listed = {e["file"] for e in stats["excluded_files"]}
    seen_samples = set()
    total_values = total_bytes = 0
    counts = []
    excluded = []
    big = 0
    for k, row in enumerate(rows, 1):
        src = dl / row["file"]
        if not src.is_file() or src.stat().st_size != int(row["size_bytes"]):
            fail(f"missing or wrong-size source {row['file']}")
        status, vals, info = parse_source(src, row)
        if status == "excluded":
            excluded.append(row["file"])
            if row["file"] not in excluded_listed or row["file"] in index:
                fail(f"{row['file']}: should be excluded ({vals}) but build disagrees")
            continue
        ir = index.get(row["file"])
        if ir is None:
            fail(f"{row['file']}: no index row")
        n = len(vals)
        expected = struct.pack(f"<{n}I", *vals)
        sp = root / ir["sample_path"]
        if sp.parent != sdir:
            fail(f"{row['file']}: sample outside series dir")
        got = sp.read_bytes()
        if got != expected:
            fail(f"{row['file']}: sample bytes differ from independent parse")
        if n < MIN_VALUES:
            fail(f"{row['file']}: only {n} values")
        lo, hi = min(vals), max(vals)
        distinct = len(set(vals))
        if lo == hi or distinct < MIN_DISTINCT:
            fail(f"{row['file']}: degenerate sample (distinct={distinct})")
        checks = {
            "dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "uint",
            "bit_width": 32, "endianness": "little", "element_size_bytes": 4,
            "sample_size_bytes": 4 * n, "value_count": n, "min": lo, "max": hi,
            "distinct": distinct, "source_records": info["records"],
            "blank_counts_rows": info["blank"], "csn_rows": info["modes"].get("csn", 0),
            "osnb_rows": info["modes"].get("osnb", 0), "source_sha256": info["sha256"],
            "sample_sha256": hashlib.sha256(got).hexdigest(), "tid": int(row["tid"]),
            "orbits": info["orbits"], "min_alt_km": info["min_alt_km"],
        }
        for key, want in checks.items():
            if ir.get(key) != want:
                fail(f"{row['file']}: index {key}={ir.get(key)!r} != {want!r}")
        seen_samples.add(sp.name)
        total_values += n
        total_bytes += 4 * n
        counts.append(n)
        big += sum(1 for v in vals if v > 65535)
        if k % 25 == 0:
            print(f"verified {k}/{len(rows)} {row['file']} n={n} max={hi}")
    if len(index) != len(seen_samples):
        fail(f"index has {len(index)} rows but {len(seen_samples)} verified samples")
    on_disk = {p.name for p in sdir.glob("*.u32")}
    if on_disk != seen_samples:
        fail(f"sample directory mismatch: extra={sorted(on_disk - seen_samples)[:5]}")
    if set(excluded) != excluded_listed:
        fail("excluded file list mismatch")
    if len(excluded) > MAX_EXCLUDED_FRACTION * len(rows):
        fail(f"{len(excluded)} files excluded")
    counts.sort()
    m = len(counts)
    median = counts[m // 2] if m % 2 else (counts[m // 2 - 1] + counts[m // 2]) / 2
    if median < 1000 or total_values < 10000:
        fail(f"below floor: values={total_values} median={median}")
    if big == 0:
        fail("no value exceeds 65535: not a genuine 32-bit stream")
    sc, tb = manifest_counts(a.manifest)
    if sc != m or tb != total_bytes:
        fail(f"manifest sample_count/total_size_bytes {sc}/{tb} != realized {m}/{total_bytes}")
    if stats["samples"] != m or stats["values"] != total_values or stats["bytes"] != total_bytes:
        fail("ingest_stats totals mismatch")
    print(f"verify ok: samples={m} values={total_values} bytes={total_bytes} median={median} "
          f"excluded={len(excluded)} values_gt_65535={big} ({big / total_values:.4%})")


if __name__ == "__main__":
    main()
