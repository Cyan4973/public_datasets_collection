#!/usr/bin/env python3
"""Independent verification for usgs_waterdata_iv_wy2024_discharge_cfs_f32.

Re-derives every sample from the stored gzip CSV responses with its own
parser (string splitting on the first five commas instead of csv, epoch
seconds instead of datetime deltas, string/float round-trip checks instead of
Decimal), re-applies the same site acceptance rules, and compares the result
byte-for-byte with the emitted samples, the index and the manifest.
"""
from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import math
from datetime import datetime, timezone
from pathlib import Path
import struct
import tomllib

DATASET_ID = "usgs_waterdata_iv_wy2024_discharge_cfs_f32"
SERIES_ID = "discharge_cfs_f32"
SLOTS = 35136
LIMIT = 50000
MIN_APPROVED = 1000
MIN_DISTINCT = 20
INDEX_KEYS = ["dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width", "endianness",
              "element_size_bytes", "sample_size_bytes", "value_count", "float_format"]
T0 = datetime(2023, 10, 1, tzinfo=timezone.utc).timestamp()
T1 = datetime(2024, 10, 1, tzinfo=timezone.utc).timestamp()


def fail(msg: str) -> None:
    raise SystemExit(f"VERIFY FAILED: {msg}")


def f32(x: float) -> float:
    return struct.unpack("<f", struct.pack("<f", x))[0]


def roundtrip_ok(text: str, stored: float) -> bool:
    x = float(text)
    if x == int(x) and abs(x) < 16777216.0:  # integral value below 2**24: must be exact
        return stored == x
    mant = text.strip().lstrip("+-").lower().split("e")[0]
    digits = mant.replace(".", "").lstrip("0").rstrip("0")
    n = max(1, len(digits))
    return n <= 6 and float(f"{stored:.{n}g}") == x


def rederive(raw: bytes) -> tuple[str, list[float]]:
    lines = gzip.decompress(raw).decode("utf-8").splitlines()
    if not lines or lines[0].strip() != "x,y,time,value,approval_status,qualifier":
        fail("unexpected CSV header")
    recs = []
    for line in lines[1:]:
        if not line.strip():
            continue
        parts = line.split(",", 5)
        if len(parts) != 6:
            fail(f"bad row {line!r}")
        ts = datetime.fromisoformat(parts[2]).timestamp()
        if not (T0 <= ts < T1):
            fail(f"timestamp outside water year {parts[2]}")
        recs.append((ts, parts[3].strip(), parts[4].strip()))
    recs.sort()
    if len({r[0] for r in recs}) != len(recs):
        fail("duplicate timestamps")
    if len(recs) >= LIMIT or len(recs) > SLOTS:
        return "finer_than_15min", []
    kept = [(t, v) for t, v, s in recs if s == "Approved" and v != ""]
    if len(kept) < MIN_APPROVED:
        return "too_few_approved", []
    deltas = [round(b[0] - a[0]) for a, b in zip(kept, kept[1:])]
    n_exact = deltas.count(900)
    n_bad = sum(1 for x in deltas if x <= 0 or x % 900 != 0)
    if n_exact * 100 < 95 * len(deltas) or n_bad * 100 > len(deltas):
        return "not_uniform_15min", []
    if any(float(v) < 0 for _, v in kept):
        return "negative_value", []
    out = []
    for _, text in kept:
        s = f32(float(text))
        if not roundtrip_ok(text, s):
            return "f32_roundtrip_failure", []
        out.append(s)
    freq: dict[float, int] = {}
    for x in out:
        freq[x] = freq.get(x, 0) + 1
    if len(freq) < MIN_DISTINCT:
        return "degenerate", []
    if max(freq.values()) * 5 >= 4 * len(out):
        return "dominant_fill_value", []
    steps = [b - a for a, b in zip(out, out[1:])]
    energy = math.fsum([x * x for x in steps])
    lag50 = math.fsum([a * b for a, b in zip(steps, steps[50:])])
    lag25 = math.fsum([a * b for a, b in zip(steps, steps[25:])])
    if energy > 0 and lag50 > 0.3 * energy and lag25 < 0:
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
    verdicts: dict[str, int] = {}
    for fields in sites:
        sid = fields[0]
        rec = inventory.get(sid)
        if not rec or rec.get("status") != "ok":
            verdicts[rec.get("status", "missing") if rec else "missing"] = verdicts.get(
                rec.get("status", "missing") if rec else "missing", 0) + 1
            continue
        raw = (ddir / f"{sid}_wy2024.csv.gz").read_bytes()
        if hashlib.sha256(raw).hexdigest() != rec["sha256"]:
            fail(f"source sha256 mismatch {sid}")
        verdict, values = rederive(raw)
        verdicts[verdict] = verdicts.get(verdict, 0) + 1
        if verdict == "accepted":
            expected[sid] = struct.pack("<%df" % len(values), *values)

    decisions_path = data / "filtered" / DATASET_ID / "site_decisions.tsv"
    build_verdicts: dict[str, int] = {}
    for line in decisions_path.read_text().splitlines()[1:]:
        if line.strip():
            v = line.split("\t")[1]
            build_verdicts[v] = build_verdicts.get(v, 0) + 1
    if build_verdicts != verdicts:
        fail(f"site decision counts differ: build={build_verdicts} verify={verdicts}")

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
        if (row["dataset_id"], row["series_id"], row["numeric_kind"], row["float_format"], row["bit_width"],
                row["endianness"], row["element_size_bytes"]) != (DATASET_ID, SERIES_ID, "float", "ieee754", 32,
                                                                   "little", 4):
            fail(f"index typing mismatch {row['sample_path']}")
        sid = row["monitoring_location_id"]
        if sid in seen or sid not in expected:
            fail(f"unexpected or duplicate site {sid}")
        seen.add(sid)
        blob = (data / row["sample_path"]).read_bytes()
        if blob != expected[sid]:
            fail(f"sample bytes differ from re-derivation {sid}")
        if len(blob) != row["sample_size_bytes"] or len(blob) != 4 * row["value_count"]:
            fail(f"size mismatch {sid}")
        vals = struct.unpack("<%df" % (len(blob) // 4), blob)
        if not all(math.isfinite(v) and v >= 0 for v in vals):
            fail(f"non-finite or negative value {sid}")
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
    print(f"verify=ok samples={len(rows)} bytes={total} values={total // 4} median_values={median} decisions={verdicts}")


if __name__ == "__main__":
    main()
