#!/usr/bin/env python3
"""Independent verification of nasa_pds_viking2_seis_event_envelope_u8.

Re-reads the three amplitude CSVs with the csv module (a separate code path
from viking.py), re-applies the same row policy (57 fields, parseable, sol >= 0,
readings 0..127, strictly increasing archive record numbers, exact duplicate
frames dropped, malformed rows capped at 0.5%) and the same sample policy
(group by DATA_ACQUISITION_SOL in archive order, >= 20 frames, mode share
<= 0.90), then byte-compares every expected sample with the emitted file and
checks samples.jsonl and the manifest totals.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import sys
import tomllib
from pathlib import Path

DATASET_ID = "nasa_pds_viking2_seis_event_envelope_u8"
SERIES_ID = "vl2_seis_event_envelope_u8"
INDEX_KEYS = ("dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width", "endianness",
              "element_size_bytes", "sample_size_bytes", "value_count")


def fail(msg: str) -> None:
    raise SystemExit(f"VERIFY FAILED: {msg}")


def expected_samples(csv_path: Path, axis: str) -> dict[str, bytes]:
    per_sol: dict[int, bytearray] = {}
    frames: dict[int, int] = {}
    seen = set()
    total = bad = 0
    prev_rec = -1
    with csv_path.open("r", encoding="ascii", newline="") as fh:
        for fields in csv.reader(fh):
            if not fields or all(not f.strip() for f in fields):
                continue
            total += 1
            if len(fields) != 57:
                bad += 1
                continue
            try:
                rec = int(fields[0])
                float(fields[1])
                sol = int(fields[2])
                _ = [int(f) for f in fields[3:6]]
                vals = [int(f) for f in fields[6:]]
            except ValueError:
                bad += 1
                continue
            if sol < 0 or any(v < 0 or v > 127 for v in vals):
                bad += 1
                continue
            if rec <= prev_rec:
                fail(f"{csv_path.name}: archive record {rec} after {prev_rec}")
            prev_rec = rec
            key = (fields[1].strip(), tuple(vals))
            if key in seen:
                continue
            seen.add(key)
            per_sol.setdefault(sol, bytearray()).extend(vals)
            frames[sol] = frames.get(sol, 0) + 1
    if total == 0 or bad > 0.005 * total:
        fail(f"{csv_path.name}: {bad} bad rows of {total}")
    out = {}
    for sol in sorted(per_sol):
        if frames[sol] < 20:
            continue
        payload = bytes(per_sol[sol])
        hist = [0] * 256
        for b in payload:
            hist[b] += 1
        if max(hist) > 0.90 * len(payload):
            continue
        out[f"samples/{DATASET_ID}/{SERIES_ID}/{axis}_sol{sol:04d}.bin"] = payload
    print(f"verify {axis}: rows={total} bad={bad} expected_samples={len(out)}")
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-dir", required=True)
    ap.add_argument("--recipe-dir", required=True)
    args = ap.parse_args()
    data_root = Path(args.data_dir)
    download_dir = data_root / "downloads" / DATASET_ID
    expected: dict[str, bytes] = {}
    for axis in ("x", "y", "z"):
        expected.update(expected_samples(download_dir / f"vpds_event_{axis}amp.csv", axis))

    index_path = data_root / "index" / DATASET_ID / "samples.jsonl"
    rows = [json.loads(line) for line in index_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    indexed = {}
    for row in rows:
        for key in INDEX_KEYS:
            if key not in row:
                fail(f"index row missing {key}: {row.get('sample_path')}")
        if (row["dataset_id"], row["series_id"], row["numeric_kind"], row["bit_width"], row["endianness"], row["element_size_bytes"]) != (
            DATASET_ID, SERIES_ID, "uint", 8, "little", 1
        ):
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
    for rel, payload in expected.items():
        row = indexed[rel]
        data = (data_root / rel).read_bytes()
        if data != payload:
            fail(f"byte mismatch {rel}")
        if row["value_count"] != len(payload) or row["sample_size_bytes"] != len(payload):
            fail(f"size fields wrong for {rel}")
        if row.get("sha256") != hashlib.sha256(payload).hexdigest():
            fail(f"sha256 wrong for {rel}")
        if len(set(payload)) < 2:
            fail(f"constant sample {rel}")
        if max(payload) > 127:
            fail(f"value above 127 in {rel}")
        if row.get("min") != min(payload) or row.get("max") != max(payload):
            fail(f"min/max wrong for {rel}")
        total_bytes += len(payload)
        sizes.append(len(payload))

    manifest = tomllib.loads((Path(args.recipe_dir) / "manifest.toml").read_text(encoding="utf-8"))
    series = [s for s in manifest["series"] if s["id"] == SERIES_ID]
    if len(series) != 1:
        fail("manifest must declare the series exactly once")
    if series[0]["sample_count"] != len(expected) or series[0]["total_size_bytes"] != total_bytes:
        fail(f"manifest totals {series[0]['sample_count']}/{series[0]['total_size_bytes']} != realized {len(expected)}/{total_bytes}")
    sizes.sort()
    median = sizes[len(sizes) // 2]
    if total_bytes < 100_000 or median < 1000:
        fail(f"below floor: bytes={total_bytes} median={median}")
    axes = {rel.rsplit("/", 1)[1][0] for rel in expected}
    if axes != {"x", "y", "z"}:
        fail(f"axes realized {sorted(axes)}")
    print(f"verify ok: samples={len(expected)} bytes={total_bytes} median_values={median} min={sizes[0]} max={sizes[-1]}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
