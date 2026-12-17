#!/usr/bin/env python3
"""Independently re-derive and check the Bedmap3 MCoRDS int32 cm thickness frames.

Uses a separate parsing path from the builder (csv module, integer string
arithmetic instead of Decimal), re-applies the same missing-value and frame
policy (drop -9999 sentinel rows; keep frames with >= 1000 valid picks whose
most common value is < 80% of picks), and compares every sample byte-for-byte
with the expected little-endian int32 payload. Also checks the sample index,
the manifest totals, and rejects constant or degenerate samples.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import sys
import tomllib
from array import array
from collections import Counter
from pathlib import Path

DATASET_ID = "bas_pdc_bedmap3_mcords_radar_ice_thickness_cm_i32"
SERIES_ID = "land_ice_thickness_cm_i32"
THICK_NAME = "land_ice_thickness (m)"
SENTINEL_CM = -999900
MIN_FRAME_VALUES = 1000
MAX_MODE_SHARE = 0.8
INDEX_KEYS = {"dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width", "endianness",
              "element_size_bytes", "sample_size_bytes", "value_count"}


def fail(msg: str) -> None:
    raise SystemExit(f"VERIFY FAIL: {msg}")


def cm_of(token: str) -> int:
    """String-arithmetic conversion: returns cm, or SENTINEL_CM for -9999."""
    neg = token.startswith("-")
    body = token[1:] if neg else token
    whole, dot, frac = body.partition(".")
    if not whole.isdigit() or (dot and not frac.isdigit()) or len(frac) > 2:
        fail(f"token {token!r} is not a <=2-decimal fixed-point number")
    cm = int(whole) * 100 + int((frac + "00")[:2])
    if neg:
        cm = -cm
    if cm < 0 and cm != SENTINEL_CM:
        fail(f"negative non-sentinel thickness {token!r}")
    return cm


def expected_frames(path: Path):
    with path.open("r", encoding="utf-8", newline="") as fh:
        lines = (ln for ln in fh if not ln.startswith("#"))
        reader = csv.reader(lines)
        header = next(reader)
        col = header.index(THICK_NAME)
        tid_col = header.index("trajectory_id")
        order: set[str] = set()
        cur = None
        vals: list[int] = []
        for row in reader:
            tid = row[tid_col]
            if tid != cur:
                if cur is not None:
                    yield cur, vals
                if tid in order:
                    fail(f"{path.name}: trajectory {tid} split")
                order.add(tid)
                cur, vals = tid, []
            cm = cm_of(row[col])
            if cm == SENTINEL_CM:
                continue
            vals.append(cm)
        if cur is not None:
            yield cur, vals


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--recipe-dir", required=True)
    p.add_argument("--data-root", required=True)
    args = p.parse_args()
    recipe = Path(args.recipe_dir)
    data_root = Path(args.data_root).resolve()
    manifest = tomllib.loads((recipe / "manifest.toml").read_text(encoding="utf-8"))
    series = [s for s in manifest["series"] if s["id"] == SERIES_ID][0]
    sources = []
    for line in (recipe / "sources.tsv").read_text(encoding="utf-8").splitlines():
        if line and not line.startswith("#"):
            name, size, sha, _ = line.split("\t")
            sources.append((name, int(size), sha))

    index_path = data_root / "index" / DATASET_ID / "samples.jsonl"
    rows = [json.loads(x) for x in index_path.read_text(encoding="utf-8").splitlines() if x.strip()]
    by_path = {}
    for r in rows:
        missing = INDEX_KEYS - set(r)
        if missing:
            fail(f"index row missing {missing}")
        if (r["dataset_id"], r["series_id"], r["numeric_kind"], r["bit_width"], r["endianness"],
                r["element_size_bytes"]) != (DATASET_ID, SERIES_ID, "int", 32, "little", 4):
            fail(f"bad index typing {r}")
        if r["sample_size_bytes"] != 4 * r["value_count"]:
            fail(f"size/value mismatch {r['sample_path']}")
        by_path[r["sample_path"]] = r
    if len(by_path) != len(rows):
        fail("duplicate sample paths in index")

    series_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    on_disk = {str(p.resolve().relative_to(data_root)) for p in series_dir.iterdir()}
    if on_disk != set(by_path):
        fail(f"sample dir and index disagree: extra={len(on_disk - set(by_path))} missing={len(set(by_path) - on_disk)}")

    checked = 0
    total_values = 0
    per_file = Counter()
    row_iter = iter(rows)
    for fidx, (name, size, sha) in enumerate(sources):
        path = data_root / "downloads" / DATASET_ID / name
        if path.stat().st_size != size:
            fail(f"{name}: size {path.stat().st_size} != {size}")
        if sha != "-":
            h = hashlib.sha256()
            with path.open("rb") as fh:
                for chunk in iter(lambda: fh.read(1 << 20), b""):
                    h.update(chunk)
            if h.hexdigest() != sha:
                fail(f"{name}: sha256 mismatch")
        for tid, vals in expected_frames(path):
            if len(vals) < MIN_FRAME_VALUES:
                continue
            top = Counter(vals).most_common(1)[0][1]
            if top / len(vals) >= MAX_MODE_SHARE:
                continue
            r = next(row_iter, None)
            if r is None or r["source_file"] != name or r["trajectory_id"] != tid:
                fail(f"{name}: expected frame {tid} next in index, got {r and (r['source_file'], r['trajectory_id'])}")
            payload = array("i", vals)
            if sys.byteorder != "little":
                payload.byteswap()
            blob = payload.tobytes()
            actual = (data_root / r["sample_path"]).read_bytes()
            if actual != blob:
                fail(f"{r['sample_path']}: bytes differ from re-derived frame")
            if r["value_count"] != len(vals) or r["min"] != min(vals) or r["max"] != max(vals):
                fail(f"{r['sample_path']}: index stats differ")
            if hashlib.sha256(actual).hexdigest() != r["sha256"]:
                fail(f"{r['sample_path']}: sha256 differs")
            if min(vals) == max(vals):
                fail(f"{r['sample_path']}: constant sample")
            if min(vals) < 0 or max(vals) > 500_000:
                fail(f"{r['sample_path']}: out-of-range value")
            checked += 1
            total_values += len(vals)
            per_file[name] += 1
        print(f"verified file={name} frames_kept={per_file[name]}", flush=True)
    if next(row_iter, None) is not None:
        fail("index has rows beyond the re-derived frames")
    if checked != series["sample_count"]:
        fail(f"manifest sample_count {series['sample_count']} != realized {checked}")
    if 4 * total_values != series["total_size_bytes"]:
        fail(f"manifest total_size_bytes {series['total_size_bytes']} != realized {4 * total_values}")
    counts = sorted(r["value_count"] for r in rows)
    median = counts[len(counts) // 2]
    if total_values < 10_000 or median < 1000:
        fail("below acceptance floor")
    if len(per_file) != len(sources):
        fail(f"only {len(per_file)} of {len(sources)} source files contributed samples")
    distinct = len({r["sha256"] for r in rows})
    if distinct != len(rows):
        fail(f"{len(rows) - distinct} duplicate sample payloads")
    print(json.dumps({"verified_samples": checked, "total_values": total_values,
                      "total_size_bytes": 4 * total_values, "median_values": median,
                      "per_file": dict(per_file)}, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
