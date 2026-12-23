#!/usr/bin/env bash
# Independently re-derive and check the built samples of
# gcp_landsat_c1_tm_b6_thermal_dn_u8: every B6 GeoTIFF is decoded again with
# the separate decoder scripts/tm_b6_independent.py and byte-compared with its
# sample; statistics are recomputed with different code paths and checked
# against the index and the shared degeneracy bounds; the index schema and the
# manifest totals are checked.
set -euo pipefail
REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="gcp_landsat_c1_tm_b6_thermal_dn_u8"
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
import tm_b6_independent as indep  # noqa: E402

DATASET_ID = os.environ["DATASET_ID"]
data_root = Path(os.environ["DATA_ROOT"])
recipe_dir = Path(os.environ["RECIPE_DIR"])
download_dir = data_root / "downloads" / DATASET_ID
scene_dir = download_dir / "scenes"
index_path = data_root / "index" / DATASET_ID / "samples.jsonl"
# Shared bounds (same values as build.sh).
EXPECTED_SCENES = 17
FILL_FRACTION_RANGE = (0.10, 0.60)
MIN_VALID = 1_000_000
MIN_DISTINCT = 16
MAX_COHERENCE = 0.6
EDGE_MARGIN = 128
MAX_CORE_ZERO_ROW_FRACTION = 0.01
MAX_SATURATED_FRACTION = 0.20
MAX_DN1_FRACTION = 0.20
ROW_STRIDE = 7   # verify estimates coherence on every 7th row with a direct loop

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
    plan = {r["product_id"]: r for r in csv.DictReader(fh, delimiter="\t")}
rows = [json.loads(line) for line in index_path.read_text(encoding="utf-8").splitlines() if line.strip()]
if len(rows) != EXPECTED_SCENES or {r["product_id"] for r in rows} != set(plan):
    raise SystemExit(f"index has {len(rows)} rows / products differ from the pinned plan")
required = {"dataset_id": DATASET_ID, "series_id": series["id"], "numeric_kind": "uint", "bit_width": 8,
            "endianness": "little", "element_size_bytes": 1, "role": "primary",
            "natural_record_kind": series["natural_record_kind"], "source_format": series["source_format"],
            "source_field": series["source_field"]}
out_dir = (data_root / series["output_path"]).resolve()
on_disk = sorted(p.name for p in out_dir.iterdir() if p.is_file())
if on_disk != sorted(Path(r["sample_path"]).name for r in rows):
    raise SystemExit("sample directory content differs from the index")

total = 0
digests = set()
fill_total = 0
for r in rows:
    for k, v in required.items():
        if r.get(k) != v:
            raise SystemExit(f"{r['product_id']}: index {k}={r.get(k)!r} != {v!r}")
    pid = r["product_id"]
    sample = data_root / r["sample_path"]
    if not re.fullmatch(rf"{re.escape(series['output_path'].rstrip('/'))}/[a-z_]+__{pid}_B6\.bin", r["sample_path"]):
        raise SystemExit(f"{pid}: unexpected sample path {r['sample_path']}")
    got = sample.read_bytes()
    src = scene_dir / f"{pid}_B6.TIF"
    src_bytes = src.read_bytes()
    if hashlib.sha256(src_bytes).hexdigest() != r["source_b6_sha256"]:
        raise SystemExit(f"{pid}: source B6 sha256 differs from the index")
    (h, w), again = indep.decode_bytes(src_bytes)
    del src_bytes
    if again != got:
        raise SystemExit(f"{pid}: independent decode differs from the sample")
    if [h, w] != r["sample_shape"] or [h, w] != [int(plan[pid]["thermal_lines"]), int(plan[pid]["thermal_samples"])]:
        raise SystemExit(f"{pid}: shape {h}x{w} != index/pinned thermal grid")
    if len(got) != h * w or r["sample_size_bytes"] != len(got) or r["value_count"] != len(got):
        raise SystemExit(f"{pid}: size bookkeeping mismatch")
    if hashlib.sha256(got).hexdigest() != r["sample_sha256"]:
        raise SystemExit(f"{pid}: sample sha256 differs from the index")
    # MTL re-read with a plain regex (not mtl.py).
    mtl_text = (scene_dir / f"{pid}_MTL.txt").read_text(encoding="latin-1")
    def field(key: str) -> str:
        m = re.search(rf"^\s*{key} = \"?([^\"\n]*)\"?\s*$", mtl_text, re.M)
        if not m:
            raise SystemExit(f"{pid}: MTL lacks {key}")
        return m.group(1)
    if (field("SPACECRAFT_ID"), field("SENSOR_ID"), field("DATA_TYPE"), field("COLLECTION_CATEGORY")) != \
            ("LANDSAT_5", "TM", "L1TP", "T1"):
        raise SystemExit(f"{pid}: MTL is not Landsat-5 TM L1TP T1")
    if (int(field("THERMAL_LINES")), int(field("THERMAL_SAMPLES"))) != (h, w):
        raise SystemExit(f"{pid}: MTL thermal grid differs")
    qmin, qmax = int(field("QUANTIZE_CAL_MIN_BAND_6")), int(field("QUANTIZE_CAL_MAX_BAND_6"))
    # Histogram by per-value counts (different path from build's Counter).
    counts = [got.count(bytes((v,))) for v in range(256)]
    fill = counts[0]
    valid = len(got) - fill
    present = [v for v in range(1, 256) if counts[v]]
    vsum = sum(v * counts[v] for v in present)
    vmin, vmax = present[0], present[-1]
    if (fill, vmin, vmax, len(present), vsum) != (r["fill_count"], r["valid_min"], r["valid_max"],
                                                  r["distinct_valid"], r["valid_sum"]):
        raise SystemExit(f"{pid}: recomputed histogram differs from the index")
    if vmin < qmin or vmax > qmax:
        raise SystemExit(f"{pid}: DN outside QUANTIZE_CAL {qmin}..{qmax}")
    ff = fill / len(got)
    if not FILL_FRACTION_RANGE[0] <= ff <= FILL_FRACTION_RANGE[1] or valid < MIN_VALID:
        raise SystemExit(f"{pid}: fill fraction {ff:.4f} / valid {valid} outside bounds")
    if len(present) < MIN_DISTINCT or vmax <= vmin:
        raise SystemExit(f"{pid}: degenerate raster")
    if counts[255] > MAX_SATURATED_FRACTION * valid or counts[1] > MAX_DN1_FRACTION * valid:
        raise SystemExit(f"{pid}: saturation bounds exceeded")
    mean = vsum / valid
    std = math.sqrt(sum(counts[v] * (v - mean) ** 2 for v in present) / valid)
    # Coherence on every ROW_STRIDE-th row, direct loop; footprint core check on every row.
    dsum = dn = 0
    nonempty = core_zero = 0
    for y in range(h):
        line = got[y * w:(y + 1) * w]
        first = len(line) - len(line.lstrip(b"\x00"))
        last = len(line.rstrip(b"\x00"))
        if last <= first:
            continue
        nonempty += 1
        if last - first > 2 * EDGE_MARGIN and 0 in line[first + EDGE_MARGIN:last - EDGE_MARGIN]:
            core_zero += 1
        if y % ROW_STRIDE == 0:
            prev = line[first]
            for x in range(first + 1, last):
                cur = line[x]
                if cur and prev:
                    dsum += abs(cur - prev)
                    dn += 1
                prev = cur
    coherence = (dsum / dn) / std if dn and std > 0 else float("inf")
    if coherence > MAX_COHERENCE:
        raise SystemExit(f"{pid}: coherence {coherence:.3f} > {MAX_COHERENCE}")
    if core_zero != r["core_zero_rows"] or core_zero > MAX_CORE_ZERO_ROW_FRACTION * nonempty:
        raise SystemExit(f"{pid}: footprint core fill rows {core_zero} (index {r['core_zero_rows']})")
    if abs(coherence - r["coherence"]) > 0.05:
        raise SystemExit(f"{pid}: sampled coherence {coherence:.4f} far from index {r['coherence']}")
    digest = r["sample_sha256"]
    if digest in digests:
        raise SystemExit(f"{pid}: duplicate sample")
    digests.add(digest)
    total += len(got)
    fill_total += fill
    print(f"verified {pid} shape={h}x{w} fill={ff:.3f} dn={vmin}..{vmax} distinct={len(present)} "
          f"coherence~{coherence:.3f} core_zero_rows={core_zero}", flush=True)
    del got, again

if series["sample_count"] != len(rows) or series["total_size_bytes"] != total:
    raise SystemExit(f"manifest sample_count/total_size_bytes {series['sample_count']}/{series['total_size_bytes']} "
                     f"!= realized {len(rows)}/{total}")
if total > 1_000_000_000:
    raise SystemExit(f"primary output {total} exceeds 1,000,000,000 bytes")
print(f"verify ok samples={len(rows)} bytes={total} fill_overall={fill_total / total:.4f}")
PY
echo "[$(date -Is)] verify done dataset=$DATASET_ID"
