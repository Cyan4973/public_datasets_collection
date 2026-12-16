#!/usr/bin/env python3
"""Independently re-derive and check the BBS per-route uint8 stop-count samples.

Uses a separate parse path from build_bbs.py (plain line splitting instead of
the csv module, incremental per-route SHA-256 instead of buffered bytes) and
re-applies the same policy: RPID 101 only, whole records with any count > 255
dropped and counted, no clipping.
"""
from __future__ import annotations

import argparse
import hashlib
import io
import json
import statistics
import sys
import zipfile
from pathlib import Path

DATASET_ID = "usgs_bbs_fifty_stop_bird_counts_u8"
SERIES_ID = "bbs_stop_count_u8"
EXPECTED_HEADER = ",".join(
    ["RouteDataID", "CountryNum", "StateNum", "Route", "RPID", "Year", "AOU"] + [f"Stop{i}" for i in range(1, 51)]
)


def fail(msg: str) -> None:
    raise SystemExit(f"VERIFY FAIL: {msg}")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--zip", required=True)
    ap.add_argument("--data-root", required=True)
    ap.add_argument("--manifest", required=True)
    args = ap.parse_args()
    data_root = Path(args.data_root)
    index_path = data_root / "index" / DATASET_ID / "samples.jsonl"
    stats_path = data_root / "filtered" / DATASET_ID / "ingest_stats.json"
    samples_dir = data_root / "samples" / DATASET_ID / SERIES_ID

    zf = zipfile.ZipFile(args.zip)
    found = {zi.filename for zi in zf.infolist() if not zi.is_dir() and zi.filename.lower().endswith(".csv")}
    members = [f"50-StopData/Fifty{i}.csv" for i in range(1, 11)]
    if found != set(members):
        fail(f"unexpected CSV members {sorted(found)}")

    digests: dict[str, "hashlib._Hash"] = {}
    lengths: dict[str, int] = {}
    nonzero_seen: dict[str, set[int]] = {}
    row_hashes: set[bytes] = set()
    dropped = 0
    dropped_vals = 0
    hist = [0] * 256
    for member in members:
        with zf.open(member) as fb:
            text = io.TextIOWrapper(fb, encoding="ascii", newline="")
            header = text.readline().rstrip("\r\n")
            if header != EXPECTED_HEADER:
                fail(f"{member} header mismatch")
            for line in text:
                line = line.rstrip("\r\n")
                if not line:
                    continue
                h = hashlib.blake2b(line.encode("ascii"), digest_size=12).digest()
                if h in row_hashes:
                    fail(f"duplicated CSV row in {member}: {line[:60]}")
                row_hashes.add(h)
                parts = line.split(",")
                if len(parts) != 57:
                    fail(f"{member}: row with {len(parts)} fields")
                if parts[4].strip() != "101":
                    continue
                counts = [int(p) for p in parts[7:]]
                if max(counts) > 255:
                    dropped += 1
                    dropped_vals += sum(c > 255 for c in counts)
                    continue
                name = "route_c%03d_s%02d_r%03d.bin" % (int(parts[1]), int(parts[2]), int(parts[3]))
                d = digests.get(name)
                if d is None:
                    d = digests[name] = hashlib.sha256()
                    lengths[name] = 0
                    nonzero_seen[name] = set()
                d.update(bytes(counts))
                lengths[name] += 50
                for c in counts:
                    hist[c] += 1
                    if c:
                        nonzero_seen[name].add(c)
        print(f"verified-parse {member}", flush=True)

    rows = [json.loads(l) for l in index_path.read_text(encoding="utf-8").splitlines() if l.strip()]
    if len(rows) != len(digests):
        fail(f"index rows {len(rows)} != re-derived routes {len(digests)}")
    files_on_disk = {p.name for p in samples_dir.glob("*.bin")}
    if files_on_disk != set(digests):
        fail(f"sample files differ from re-derived routes: extra={sorted(files_on_disk - set(digests))[:5]} "
             f"missing={sorted(set(digests) - files_on_disk)[:5]}")
    total = 0
    sizes = []
    for row in rows:
        for key, want in (("dataset_id", DATASET_ID), ("series_id", SERIES_ID), ("numeric_kind", "uint"),
                          ("bit_width", 8), ("endianness", "little"), ("element_size_bytes", 1)):
            if row.get(key) != want:
                fail(f"index {row.get('sample_path')} {key}={row.get(key)!r}")
        path = data_root / row["sample_path"]
        name = path.name
        if name not in digests:
            fail(f"index row for unknown route {name}")
        blob = path.read_bytes()
        if len(blob) != lengths[name] or row["sample_size_bytes"] != len(blob) or row["value_count"] != len(blob):
            fail(f"{name}: size mismatch")
        if len(blob) % 50:
            fail(f"{name}: not a whole number of 50-stop records")
        if hashlib.sha256(blob).hexdigest() != digests[name].hexdigest():
            fail(f"{name}: content differs from independent re-derivation")
        if row.get("sha256") != digests[name].hexdigest():
            fail(f"{name}: index sha256 mismatch")
        if row.get("min") != min(blob) or row.get("max") != max(blob):
            fail(f"{name}: index min/max mismatch")
        if min(blob) == max(blob):
            fail(f"{name}: constant sample")
        total += len(blob)
        sizes.append(len(blob))

    stats = json.loads(stats_path.read_text(encoding="utf-8"))
    if stats.get("dropped_records_over_255") != dropped or stats.get("dropped_values_over_255") != dropped_vals:
        fail(f"drop policy mismatch: stats={stats.get('dropped_records_over_255')}/"
             f"{stats.get('dropped_values_over_255')} rederived={dropped}/{dropped_vals}")

    import tomllib
    manifest = tomllib.loads(Path(args.manifest).read_text(encoding="utf-8"))
    series = [s for s in manifest["series"] if s["id"] == SERIES_ID]
    if len(series) != 1:
        fail("manifest series missing")
    if series[0]["sample_count"] != len(rows) or series[0]["total_size_bytes"] != total:
        fail(f"manifest scope mismatch: manifest={series[0]['sample_count']}/{series[0]['total_size_bytes']} "
             f"realized={len(rows)}/{total}")

    nvals = sum(hist)
    zero_frac = hist[0] / nvals
    distinct = sum(1 for c in hist if c)
    median = statistics.median(sizes)
    if len(rows) < 1000:
        fail(f"too few routes: {len(rows)}")
    if median < 1000:
        fail(f"median sample {median} < 1000 values")
    if not (0.5 < zero_frac < 0.97):
        fail(f"degenerate zero fraction {zero_frac:.4f}")
    if distinct < 100 or max(i for i, c in enumerate(hist) if c) < 100:
        fail(f"degenerate value support distinct={distinct}")
    print(f"verify ok routes={len(rows)} values={nvals} bytes={total} median_values={median} "
          f"zero_fraction={zero_frac:.4f} distinct_values={distinct} dropped_records={dropped} "
          f"dropped_values_over_255={dropped_vals}")


if __name__ == "__main__":
    sys.exit(main())
