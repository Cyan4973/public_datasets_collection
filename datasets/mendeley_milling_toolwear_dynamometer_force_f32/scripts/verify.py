#!/usr/bin/env python3
"""Independent verification for mendeley_milling_toolwear_dynamometer_force_f32.

Re-checks every download against runs.tsv (size + sha256), re-decodes every
run, and requires each emitted sample to equal the decoded force_sensor axis
byte for byte.  Also checks the 25 kHz time axis (time_sensor) has the same
length as the force axes, the index schema and values (recomputed from the
stored float32 bytes), absence of stray/duplicate samples, the missing-value
policy (no NaN/Inf), non-degeneracy, floors, the 1 GB cap, and that manifest
sample_count / total_size_bytes match the realized output.
"""
from __future__ import annotations

import argparse
import array
import csv
import hashlib
import json
import math
import statistics
import sys
import tomllib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import mill_h5  # noqa: E402

DATASET_ID = "mendeley_milling_toolwear_dynamometer_force_f32"
AXES = ("x", "y", "z")
SERIES = [f"force_sensor_{a}_f32" for a in AXES]
REQUIRED = {"dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width", "endianness",
            "element_size_bytes", "sample_size_bytes", "value_count", "float_format"}


def fail(msg: str) -> None:
    raise SystemExit(f"VERIFY FAIL: {msg}")


def floats(data: bytes) -> array.array:
    values = array.array("f")
    values.frombytes(data)
    if sys.byteorder != "little":
        values.byteswap()
    return values


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--repo-root", required=True)
    ap.add_argument("--recipe-dir", required=True)
    ap.add_argument("--data-dir", required=True)
    args = ap.parse_args()
    data_root = Path(args.data_dir)
    if not data_root.is_absolute():
        data_root = Path(args.repo_root) / data_root
    recipe = Path(args.recipe_dir)
    downloads = data_root / "downloads" / DATASET_ID / "runs"
    with open(recipe / "runs.tsv", newline="", encoding="utf-8") as fh:
        runs = {r["filename"]: r for r in csv.DictReader(fh, delimiter="\t")}
    if len(runs) != 297:
        fail(f"runs.tsv has {len(runs)} unique runs")
    index_path = data_root / "index" / DATASET_ID / "samples.jsonl"
    rows = [json.loads(line) for line in index_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    by_key = {}
    for r in rows:
        missing = REQUIRED - set(r)
        if missing:
            fail(f"index row lacks {sorted(missing)}")
        if (r["dataset_id"], r["numeric_kind"], r["bit_width"], r["endianness"], r["element_size_bytes"],
                r["float_format"]) != (DATASET_ID, "float", 32, "little", 4, "ieee754"):
            fail(f"bad index typing {r['sample_path']}")
        if r["series_id"] not in SERIES:
            fail(f"unexpected series {r['series_id']}")
        key = (r["series_id"], r["source_file"])
        if key in by_key:
            fail(f"duplicate index row {key}")
        by_key[key] = r
    if len(by_key) != 3 * len(runs):
        fail(f"index has {len(by_key)} rows, expected {3 * len(runs)}")
    # stray sample files
    for sid in SERIES:
        on_disk = {p.name for p in (data_root / "samples" / DATASET_ID / sid).glob("*")}
        expected = {Path(by_key[(sid, name)]["sample_path"]).name for name in runs}
        if on_disk != expected:
            fail(f"{sid}: sample files on disk differ from index ({len(on_disk)} vs {len(expected)})")
    digests = set()
    max_hold = 0
    lengths = []
    for i, (name, run) in enumerate(runs.items(), 1):
        src = downloads / name
        blob = src.read_bytes()
        if len(blob) != int(run["size"]) or hashlib.sha256(blob).hexdigest() != run["sha256"]:
            fail(f"download {name} does not match pinned size/sha256")
        f = mill_h5.H5File(blob)
        for label in ("machine", "tool", "run", "wear"):
            if f.read_int_scalar(f"/labels/{label}") != int(run[label]):
                fail(f"{name}: label {label} mismatch")
        tshape, _es, tdata = f.read_dataset("/signals_sensor/time_sensor")
        times = floats(tdata)
        n = tshape[1]
        if abs((times[-1] - times[0]) / (n - 1) - 4e-5) > 1e-9:
            fail(f"{name}: time axis is not 25 kHz")
        lengths.append(n)
        for axis, sid in zip(AXES, SERIES):
            shape, esize, data = f.read_dataset(f"/signals_sensor/force_sensor_{axis}")
            if shape != (1, n) or esize != 4:
                fail(f"{name}: {axis} shape {shape} != (1, {n})")
            r = by_key[(sid, name)]
            sample = (data_root / r["sample_path"]).read_bytes()
            if sample != data:
                fail(f"{r['sample_path']} differs from decoded source")
            if r["value_count"] != n or r["sample_size_bytes"] != 4 * n or len(sample) != 4 * n:
                fail(f"{r['sample_path']}: size fields wrong")
            digest = hashlib.sha256(sample).hexdigest()
            if digest != r["sha256"] or digest in digests:
                fail(f"{r['sample_path']}: sha256 mismatch or duplicate sample")
            digests.add(digest)
            values = floats(sample)
            total = math.fsum(values)
            if not math.isfinite(total):
                fail(f"{r['sample_path']}: non-finite values")
            lo, hi = min(values), max(values)
            if (lo, hi) != (r["min"], r["max"]):
                fail(f"{r['sample_path']}: min/max mismatch")
            unique = len(set(values))
            # Upstream floats sit on a coarse grid in some runs (observed down to
            # ~22% unique values with full force dynamics), so the floor is 10%.
            if lo == hi or unique < n // 10 or unique != r["unique_values"]:
                fail(f"{r['sample_path']}: degenerate ({unique} unique of {n})")
            longest = cur = 0
            for k in range(1, n):
                cur = cur + 1 if values[k] == values[k - 1] else 0
                if cur > longest:
                    longest = cur
            if longest >= 250:
                fail(f"{r['sample_path']}: stuck signal ({longest + 1} identical consecutive values)")
            max_hold = max(max_hold, longest + 1)
            if hi - lo < 10.0:
                fail(f"{r['sample_path']}: force range {hi - lo:.3f} N implausibly small")
        if i % 50 == 0:
            print(f"verified {i}/{len(runs)} runs", flush=True)
    # manifest scope
    manifest = tomllib.loads((recipe / "manifest.toml").read_text(encoding="utf-8"))
    series_cfg = {s["id"]: s for s in manifest["series"]}
    total_bytes = 0
    total_values = 0
    sizes = []
    for sid in SERIES:
        recs = [r for r in rows if r["series_id"] == sid]
        nbytes = sum(r["sample_size_bytes"] for r in recs)
        cfg = series_cfg.get(sid)
        if cfg is None or cfg.get("role") != "primary":
            fail(f"manifest lacks primary series {sid}")
        if cfg["sample_count"] != len(recs) or cfg["total_size_bytes"] != nbytes:
            fail(f"manifest {sid}: sample_count/total_size_bytes {cfg['sample_count']}/{cfg['total_size_bytes']} "
                 f"!= realized {len(recs)}/{nbytes}")
        total_bytes += nbytes
        total_values += sum(r["value_count"] for r in recs)
        sizes += [r["value_count"] for r in recs]
    if set(series_cfg) != set(SERIES):
        fail(f"manifest series {sorted(series_cfg)} != {SERIES}")
    if manifest.get("sample_count") not in (None, len(rows)) or manifest.get("total_size_bytes") not in (None, total_bytes):
        fail("manifest top-level sample_count/total_size_bytes mismatch")
    if total_values < 10_000 or statistics.median(sizes) < 1_000:
        fail("below acceptance floor")
    if total_bytes > 1_000_000_000:
        fail(f"primary output {total_bytes} exceeds 1 GB")
    print(f"verify ok runs={len(runs)} samples={len(rows)} primary_values={total_values} "
          f"primary_bytes={total_bytes} run_length_min={min(lengths)} run_length_max={max(lengths)} "
          f"median_sample_values={statistics.median(sizes)} longest_hold={max_hold}")


if __name__ == "__main__":
    main()
