#!/usr/bin/env python3
"""Independent verification of nasa_pds_viking2_seis_highrate_velocity_i8.

Re-reads VPDS_HIGH_XDAT.CSV with the csv module and the array module (a
separate code path from viking_high.py), re-applies the same row policy
(89 fields, parseable, sol >= 0, hour 0..24, minute 0..59, second 0..60, readings
-128..127, strictly increasing archive record numbers, all-zero dropout rows
dropped and session-breaking, exact duplicate rows dropped and transparent,
malformed rows capped at 0.5%) and the same session policy (archive order,
continuation when 3.0 <= dt <= 6.2 s with t = sol*88775.24 + h*3600 + m*60 + s,
>= 6 rows, mode share < 0.90), in two passes (row classification, then
segmentation), then byte-compares every expected sample with the emitted file
and checks samples.jsonl and the manifest totals.
"""
from __future__ import annotations

import argparse
import array
import csv
import hashlib
import json
import sys
import tomllib
from pathlib import Path

DATASET_ID = "nasa_pds_viking2_seis_highrate_velocity_i8"
SERIES_ID = "vl2_seis_highrate_x_velocity_i8"
INDEX_KEYS = ("dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width", "endianness",
              "element_size_bytes", "sample_size_bytes", "value_count")
BREAK = None


def fail(msg: str) -> None:
    raise SystemExit(f"VERIFY FAILED: {msg}")


def classify_rows(csv_path: Path) -> list:
    """Pass 1: list of kept rows (rec, t, sol, h, m, s, values) with BREAK markers."""
    out: list = []
    seen = set()
    total = bad = 0
    prev_rec = -1
    with csv_path.open("r", encoding="ascii", newline="") as fh:
        for fields in csv.reader(fh):
            if not fields or all(not f.strip() for f in fields):
                continue
            total += 1
            if len(fields) != 89:
                bad += 1
                out.append(BREAK)
                continue
            try:
                rec = int(fields[0])
                float(fields[1])
                sol, h, m, s = map(int, fields[2:6])
                vals = list(map(int, fields[6:]))
            except ValueError:
                bad += 1
                out.append(BREAK)
                continue
            if sol < 0 or h < 0 or h > 24 or m < 0 or m > 59 or s < 0 or s > 60:
                bad += 1
                out.append(BREAK)
                continue
            if rec <= prev_rec:
                fail(f"archive record {rec} after {prev_rec}")
            prev_rec = rec
            if any(v < -128 or v > 127 for v in vals):
                bad += 1
                out.append(BREAK)
                continue
            if all(v == 0 for v in vals):
                out.append(BREAK)
                continue
            key = (fields[1].strip(), sol, h, m, s, tuple(vals))
            if key in seen:
                continue  # duplicate: transparent for continuity
            seen.add(key)
            out.append((rec, sol * 88775.24 + h * 3600 + m * 60 + s, sol, h, m, s, vals))
    if total == 0 or bad > 0.005 * total:
        fail(f"{bad} bad rows of {total}")
    print(f"verify rows={total} bad={bad}")
    return out


def segment(items: list) -> list[list]:
    """Pass 2: split kept rows into sessions."""
    sessions: list[list] = []
    prev = BREAK
    for item in items:
        if item is BREAK:
            prev = BREAK
            continue
        if prev is not BREAK and 3.0 <= item[1] - prev[1] <= 6.2:
            sessions[-1].append(item)
        else:
            sessions.append([item])
        prev = item
    return sessions


def expected_samples(csv_path: Path) -> dict[str, tuple[bytes, list]]:
    out = {}
    for sess in segment(classify_rows(csv_path)):
        if len(sess) < 6:
            continue
        arr = array.array("b")
        for row in sess:
            arr.extend(row[6])
        payload = arr.tobytes()
        hist = [0] * 256
        for b in payload:
            hist[b] += 1
        if max(hist) >= 0.90 * len(payload):
            continue
        first = sess[0]
        name = "x_sol%04d_%02d%02d%02d_r%06d.bin" % (first[2], first[3], first[4], first[5], first[0])
        rel = f"samples/{DATASET_ID}/{SERIES_ID}/{name}"
        if rel in out:
            fail(f"duplicate expected name {rel}")
        out[rel] = (payload, sess)
    print(f"verify expected_samples={len(out)}")
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-dir", required=True)
    ap.add_argument("--recipe-dir", required=True)
    args = ap.parse_args()
    data_root = Path(args.data_dir)
    download_dir = data_root / "downloads" / DATASET_ID
    expected = expected_samples(download_dir / "vpds_high_xdat.csv")

    index_path = data_root / "index" / DATASET_ID / "samples.jsonl"
    rows = [json.loads(line) for line in index_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    indexed = {}
    for row in rows:
        for key in INDEX_KEYS:
            if key not in row:
                fail(f"index row missing {key}: {row.get('sample_path')}")
        if (row["dataset_id"], row["series_id"], row["numeric_kind"], row["bit_width"], row["endianness"],
                row["element_size_bytes"]) != (DATASET_ID, SERIES_ID, "int", 8, "little", 1):
            fail(f"index row has wrong type fields: {row['sample_path']}")
        if row["sample_path"] in indexed:
            fail(f"duplicate index row {row['sample_path']}")
        indexed[row["sample_path"]] = row
    if set(indexed) != set(expected):
        missing = sorted(set(expected) - set(indexed))[:5]
        extra = sorted(set(indexed) - set(expected))[:5]
        fail(f"sample set mismatch: missing={missing} extra={extra}")
    on_disk = sorted(str(p.relative_to(data_root)) for p in (data_root / "samples" / DATASET_ID / SERIES_ID).glob("*.bin"))
    if on_disk != sorted(expected):
        fail("sample directory holds files not in the expected set")

    total_bytes = 0
    sizes = []
    for rel, (payload, sess) in expected.items():
        row = indexed[rel]
        data = (data_root / rel).read_bytes()
        if data != payload:
            fail(f"byte mismatch {rel}")
        if row["value_count"] != len(payload) or row["sample_size_bytes"] != len(payload) or len(payload) != 83 * len(sess):
            fail(f"size fields wrong for {rel}")
        if row.get("rows") != len(sess) or row.get("first_archived_record") != sess[0][0] or row.get("last_archived_record") != sess[-1][0]:
            fail(f"row bookkeeping wrong for {rel}")
        if row.get("sha256") != hashlib.sha256(payload).hexdigest():
            fail(f"sha256 wrong for {rel}")
        vals = array.array("b", payload)
        if len(set(vals)) < 2:
            fail(f"constant sample {rel}")
        if row.get("min") != min(vals) or row.get("max") != max(vals):
            fail(f"min/max wrong for {rel}")
        total_bytes += len(payload)
        sizes.append(len(payload))

    manifest = tomllib.loads((Path(args.recipe_dir) / "manifest.toml").read_text(encoding="utf-8"))
    series = [s for s in manifest["series"] if s["id"] == SERIES_ID]
    if len(series) != 1 or len(manifest["series"]) != 1:
        fail("manifest must declare exactly this one series")
    if series[0]["sample_count"] != len(expected) or series[0]["total_size_bytes"] != total_bytes:
        fail(f"manifest totals {series[0]['sample_count']}/{series[0]['total_size_bytes']} != realized {len(expected)}/{total_bytes}")
    sizes.sort()
    median = sizes[len(sizes) // 2]
    if total_bytes < 100_000 or median < 1000 or len(sizes) < 20:
        fail(f"below floor: samples={len(sizes)} bytes={total_bytes} median={median}")
    print(f"verify ok: samples={len(expected)} bytes={total_bytes} median_values={median} min={sizes[0]} max={sizes[-1]}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
