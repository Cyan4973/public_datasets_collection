#!/usr/bin/env python3
"""Independent verification for usgs_waterdata_iv_gage_height_centift_i16.

Re-derives every sample from the stored gzip CSV responses with its own
parser (string splitting and float-based lattice check rather than the build's
csv/Decimal path), re-applies the same site acceptance rules, and compares the
result byte-for-byte with the emitted samples, the index and the manifest.
"""
from __future__ import annotations

import argparse
import gzip
import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path
import struct
import tomllib

DATASET_ID = "usgs_waterdata_iv_gage_height_centift_i16"
SERIES_ID = "gage_height_centift_i16"
SLOTS = 35040
MIN_APPROVED = 28032
LO, HI = -200, 32767
MIN_DISTINCT = 20
INDEX_KEYS = ["dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width", "endianness",
              "element_size_bytes", "sample_size_bytes", "value_count"]
T0 = datetime(2022, 10, 1, tzinfo=timezone.utc).timestamp()
T1 = datetime(2023, 10, 1, tzinfo=timezone.utc).timestamp()


def fail(msg: str) -> None:
    raise SystemExit(f"VERIFY FAILED: {msg}")


def rederive(raw: bytes) -> tuple[str, list[int]]:
    lines = gzip.decompress(raw).decode("utf-8").splitlines()
    if not lines or lines[0].strip() != "x,y,time,value,approval_status":
        fail("unexpected CSV header")
    recs = []
    for line in lines[1:]:
        if not line.strip():
            continue
        parts = line.split(",")
        if len(parts) != 5:
            fail(f"bad row {line!r}")
        ts = datetime.fromisoformat(parts[2]).timestamp()
        if not (T0 <= ts < T1):
            fail(f"timestamp outside water year {parts[2]}")
        recs.append((ts, parts[3].strip(), parts[4].strip()))
    recs.sort()
    if len({r[0] for r in recs}) != len(recs):
        fail("duplicate timestamps")
    if len(recs) > SLOTS:
        return "finer_than_15min", []
    kept = [(t, v) for t, v, s in recs if s == "Approved" and v != ""]
    if len(kept) < MIN_APPROVED:
        return "incomplete_approved", []
    bad_steps = sum(1 for a, b in zip(kept, kept[1:]) if round(b[0] - a[0]) <= 0 or round(b[0] - a[0]) % 900)
    if bad_steps * 100 > len(kept) - 1:
        return "irregular_cadence", []
    out = []
    for _, text in kept:
        x = float(text) * 100.0
        n = round(x)
        if abs(x - n) > 1e-6 * max(1.0, abs(x)):
            return "off_0p01ft_lattice", []
        if "." in text and len(text.split(".")[1].rstrip("0")) > 2:
            return "off_0p01ft_lattice", []
        out.append(n)
    if min(out) < LO or max(out) > HI:
        return "out_of_range", []
    if len(set(out)) < MIN_DISTINCT:
        return "degenerate", []
    steps = [b - a for a, b in zip(out, out[1:])]
    energy = 0
    for x in steps:
        energy += x * x
    lag50 = 0
    for a, b in zip(steps, steps[50:]):
        lag50 += a * b
    lag25 = 0
    for a, b in zip(steps, steps[25:]):
        lag25 += a * b
    if energy > 0 and lag50 * 10 > energy * 3 and lag25 < 0:
        return "tidal_signature", []
    return "accepted", out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-dir", required=True)
    ap.add_argument("--recipe-dir", required=True)
    args = ap.parse_args()
    data = Path(args.data_dir)
    recipe = Path(args.recipe_dir)
    manifest = tomllib.loads((recipe / "manifest.toml").read_text())
    if manifest.get("dataset_id") != DATASET_ID:
        fail("manifest dataset_id mismatch")
    series = {s["id"]: s for s in manifest["series"]}
    if set(series) != {SERIES_ID}:
        fail(f"unexpected manifest series {sorted(series)}")

    sites = [l.split("\t") for l in (recipe / "sites.tsv").read_text().splitlines()[1:] if l.strip()]
    ddir = data / "downloads" / DATASET_ID
    inventory = {r["monitoring_location_id"]: r for r in json.loads((ddir / "download_inventory.json").read_text())}
    expected: dict[str, bytes] = {}
    for fields in sites:
        sid = fields[0]
        rec = inventory.get(sid)
        if not rec or rec.get("status") != "ok":
            continue
        raw = (ddir / f"{sid}_wy2023.csv.gz").read_bytes()
        if hashlib.sha256(raw).hexdigest() != rec["sha256"]:
            fail(f"source sha256 mismatch {sid}")
        verdict, values = rederive(raw)
        if verdict == "accepted":
            expected[sid] = struct.pack("<%dh" % len(values), *values)

    rows = [json.loads(l) for l in (data / "index" / DATASET_ID / "samples.jsonl").read_text().splitlines() if l.strip()]
    if len(rows) != len(expected):
        fail(f"index rows {len(rows)} != re-derived accepted sites {len(expected)}")
    seen = set()
    total = 0
    sizes = []
    for row in rows:
        for key in INDEX_KEYS:
            if key not in row:
                fail(f"index missing {key}")
        if (row["dataset_id"], row["series_id"], row["numeric_kind"], row["bit_width"], row["endianness"],
                row["element_size_bytes"]) != (DATASET_ID, SERIES_ID, "int", 16, "little", 2):
            fail(f"index typing mismatch {row['sample_path']}")
        sid = row["monitoring_location_id"]
        if sid in seen or sid not in expected:
            fail(f"unexpected or duplicate site {sid}")
        seen.add(sid)
        blob = (data / row["sample_path"]).read_bytes()
        if blob != expected[sid]:
            fail(f"sample bytes differ from re-derivation {sid}")
        if len(blob) != row["sample_size_bytes"] or len(blob) != 2 * row["value_count"]:
            fail(f"size mismatch {sid}")
        vals = struct.unpack("<%dh" % (len(blob) // 2), blob)
        if min(vals) == max(vals):
            fail(f"constant sample {sid}")
        if (min(vals), max(vals)) != (row["min"], row["max"]):
            fail(f"min/max mismatch {sid}")
        total += len(blob)
        sizes.append(row["value_count"])
    files = sorted(p.name for p in (data / "samples" / DATASET_ID / SERIES_ID).glob("*"))
    if len(files) != len(rows):
        fail(f"sample directory has {len(files)} files, index has {len(rows)}")
    s = series[SERIES_ID]
    if s["sample_count"] != len(rows) or s["total_size_bytes"] != total:
        fail(f"manifest sample_count/total_size_bytes {s['sample_count']}/{s['total_size_bytes']} != realized {len(rows)}/{total}")
    sizes.sort()
    median = sizes[len(sizes) // 2]
    if len(rows) < 50 or median < 1000:
        fail(f"too few or too small samples: {len(rows)} median={median}")
    print(f"verify=ok samples={len(rows)} bytes={total} values={total // 2} median_values={median}")


if __name__ == "__main__":
    main()
