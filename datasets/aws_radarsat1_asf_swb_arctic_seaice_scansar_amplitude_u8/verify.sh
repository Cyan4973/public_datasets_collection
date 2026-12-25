#!/usr/bin/env bash
# Independently re-derive and check the built samples of
# aws_radarsat1_asf_swb_arctic_seaice_scansar_amplitude_u8: every COG is
# decoded again with the separate decoder scripts/rs1_independent.py and
# byte-compared with its sample; statistics are recomputed with different
# code paths and checked against the index and the shared degeneracy bounds;
# index schema, source receipts and manifest totals are checked.
set -euo pipefail
REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="aws_radarsat1_asf_swb_arctic_seaice_scansar_amplitude_u8"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/verify.$RUN_TS.log" "$LOG_DIR/verify.latest.log") 2>&1
echo "[$(date -Is)] verify start dataset=$DATASET_ID"
export DATA_ROOT RECIPE_DIR DATASET_ID
export PYTHONDONTWRITEBYTECODE=1

python3 - <<'PY'
from __future__ import annotations

import csv
import hashlib
import json
import math
import os
import re
import sys
import tomllib
from pathlib import Path

sys.path.insert(0, str(Path(os.environ["RECIPE_DIR"]) / "scripts"))
import rs1_independent as indep  # noqa: E402

DATASET_ID = os.environ["DATASET_ID"]
data_root = Path(os.environ["DATA_ROOT"])
recipe_dir = Path(os.environ["RECIPE_DIR"])
download_dir = data_root / "downloads" / DATASET_ID
scene_dir = download_dir / "scenes"
index_path = data_root / "index" / DATASET_ID / "samples.jsonl"
# Shared bounds (same values as build.sh).
EXPECTED_SCENES = 8
WIDTH = HEIGHT = 11000
ZERO_FRACTION_RANGE = (0.02, 0.60)
MIN_NONZERO = 50_000_000
MIN_DISTINCT = 64
MAX_SAT255_FRACTION = 0.02
CORE_BOX = (0.25, 0.75)
MAX_CORE_ZERO_FRACTION = 0.01
MAX_ROUGHNESS = 1.3
ROW_OFFSET, ROW_STRIDE = 8, 16   # verify samples rows 8, 24, 40, ... (build uses 0, 16, ...)

manifest = tomllib.loads((recipe_dir / "manifest.toml").read_text(encoding="utf-8"))
primaries = [s for s in manifest["series"] if s.get("role") == "primary"]
if len(primaries) != 1:
    raise SystemExit("expected exactly one primary series")
series = primaries[0]
for key in ("role", "representation_class", "natural_record_kind", "source_format", "source_field",
            "numeric_kind", "bit_width", "endianness", "sample_count", "total_size_bytes", "output_path"):
    if key not in series:
        raise SystemExit(f"manifest series lacks {key}")

with (recipe_dir / "sources.tsv").open(encoding="utf-8", newline="") as fh:
    plan = {r["scene_id"]: r for r in csv.DictReader(fh, delimiter="\t")}
with (download_dir / "download_receipts.tsv").open(encoding="utf-8", newline="") as fh:
    receipts = {r["scene_id"]: r for r in csv.DictReader(fh, delimiter="\t")}
rows = [json.loads(line) for line in index_path.read_text(encoding="utf-8").splitlines() if line.strip()]
if len(rows) != EXPECTED_SCENES or {r["scene_id"] for r in rows} != set(plan):
    raise SystemExit(f"index has {len(rows)} rows / scenes differ from the pinned plan")
required = {"dataset_id": DATASET_ID, "series_id": series["id"], "numeric_kind": "uint", "bit_width": 8,
            "endianness": "little", "element_size_bytes": 1, "role": "primary",
            "natural_record_kind": series["natural_record_kind"], "source_format": series["source_format"],
            "source_field": series["source_field"], "sample_shape": [HEIGHT, WIDTH]}
out_dir = data_root / series["output_path"]
on_disk = sorted(p.name for p in out_dir.iterdir() if p.is_file())
if on_disk != sorted(Path(r["sample_path"]).name for r in rows):
    raise SystemExit("sample directory content differs from the index")

total = 0
digests = set()
zero_total = 0
for r in rows:
    sid = r["scene_id"]
    for k, v in required.items():
        if r.get(k) != v:
            raise SystemExit(f"{sid}: index {k}={r.get(k)!r} != {v!r}")
    if r["sample_path"] != f"{series['output_path'].rstrip('/')}/{sid}.bin":
        raise SystemExit(f"{sid}: unexpected sample path {r['sample_path']}")
    p = plan[sid]
    if r["source_key"] != p["key"] or r["source_etag"] != p["etag"]:
        raise SystemExit(f"{sid}: index source key/etag differ from the pin")
    src_bytes = (scene_dir / Path(p["key"]).name).read_bytes()
    src_sha = hashlib.sha256(src_bytes).hexdigest()
    if src_sha != r["source_sha256"] or src_sha != receipts[sid]["sha256"] or len(src_bytes) != int(p["size_bytes"]):
        raise SystemExit(f"{sid}: source file differs from receipt/index")
    (h, w), again = indep.decode_file_bytes(src_bytes)
    del src_bytes
    got = (data_root / r["sample_path"]).read_bytes()
    if (h, w) != (HEIGHT, WIDTH) or again != got:
        raise SystemExit(f"{sid}: independent decode differs from the sample")
    del again
    n = len(got)
    if n != h * w or r["sample_size_bytes"] != n or r["value_count"] != n:
        raise SystemExit(f"{sid}: size bookkeeping mismatch")
    if hashlib.sha256(got).hexdigest() != r["sample_sha256"]:
        raise SystemExit(f"{sid}: sample sha256 differs from the index")
    counts = [got.count(bytes((v,))) for v in range(256)]
    zeros = counts[0]
    nz = n - zeros
    present = [v for v in range(1, 256) if counts[v]]
    if not present:
        raise SystemExit(f"{sid}: all-zero sample")
    vsum = sum(v * counts[v] for v in present)
    if (zeros, present[0], present[-1], len(present), vsum, counts[255]) != (
            r["zero_count"], r["nonzero_min"], r["nonzero_max"], r["distinct_nonzero"], r["nonzero_sum"],
            r["sat255_count"]):
        raise SystemExit(f"{sid}: recomputed histogram differs from the index")
    if r["min"] != (0 if zeros else present[0]) or r["max"] != present[-1]:
        raise SystemExit(f"{sid}: index min/max differ")
    zf = zeros / n
    if not ZERO_FRACTION_RANGE[0] <= zf <= ZERO_FRACTION_RANGE[1] or nz < MIN_NONZERO:
        raise SystemExit(f"{sid}: zero fraction {zf:.4f} / nonzero {nz} outside bounds")
    if len(present) < MIN_DISTINCT or counts[255] > MAX_SAT255_FRACTION * nz:
        raise SystemExit(f"{sid}: degenerate or saturated raster")
    mean = vsum / nz
    std = math.sqrt(sum(counts[v] * (v - mean) ** 2 for v in present) / nz)
    r0, r1 = int(HEIGHT * CORE_BOX[0]), int(HEIGHT * CORE_BOX[1])
    c0, c1 = int(WIDTH * CORE_BOX[0]), int(WIDTH * CORE_BOX[1])
    core_zero = 0
    for y in range(r0, r1):
        seg = got[y * WIDTH + c0:y * WIDTH + c1]
        core_zero += len(seg) - len(seg.replace(b"\x00", b""))
    if core_zero != r["core_zero_count"] or core_zero > MAX_CORE_ZERO_FRACTION * (r1 - r0) * (c1 - c0):
        raise SystemExit(f"{sid}: central box zeros {core_zero} (index {r['core_zero_count']})")
    dsum = dn = 0
    for y in range(ROW_OFFSET, HEIGHT, ROW_STRIDE):
        row = got[y * WIDTH:(y + 1) * WIDTH]
        for a, b in zip(row, row[1:]):
            if a and b:
                dsum += a - b if a > b else b - a
                dn += 1
    rough = (dsum / dn) / std if dn and std > 0 else float("inf")
    if rough > MAX_ROUGHNESS or abs(rough - r["roughness"]) > 0.05:
        raise SystemExit(f"{sid}: roughness {rough:.3f} (index {r['roughness']}) out of bounds")
    if r["sample_sha256"] in digests:
        raise SystemExit(f"{sid}: duplicate sample")
    digests.add(r["sample_sha256"])
    total += n
    zero_total += zeros
    print(f"verified {sid} zero={zf:.4f} dn={present[0]}..{present[-1]} distinct={len(present)} "
          f"mean={mean:.2f} std={std:.2f} rough~{rough:.3f} core_zero={core_zero}", flush=True)
    del got

if series["sample_count"] != len(rows) or series["total_size_bytes"] != total:
    raise SystemExit(f"manifest sample_count/total_size_bytes {series['sample_count']}/{series['total_size_bytes']} "
                     f"!= realized {len(rows)}/{total}")
if total > 1_000_000_000:
    raise SystemExit(f"primary output {total} exceeds 1,000,000,000 bytes")
print(f"verify ok samples={len(rows)} bytes={total} zero_overall={zero_total / total:.4f}")
PY
echo "[$(date -Is)] verify done dataset=$DATASET_ID"
