#!/usr/bin/env bash
# Decode the downloaded Landsat-5 TM Collection-1 L1TP band-6 GeoTIFFs (local
# files only) into raw uint8 rasters, one sample per scene, in source order:
# rows north->south, columns west->east (UTM grid), zero fill kept in place.
set -euo pipefail
REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="gcp_landsat_c1_tm_b6_thermal_dn_u8"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID"
export DATA_ROOT RECIPE_DIR DATASET_ID
export PYTHONDONTWRITEBYTECODE=1
python3 "$RECIPE_DIR/scripts/tm_b6_tiff.py" selftest

python3 - <<'PY'
from __future__ import annotations

import array
import base64
import csv
import hashlib
import json
import math
import os
import shutil
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(os.environ["RECIPE_DIR"]) / "scripts"))
import mtl as mtlmod  # noqa: E402
import tm_b6_tiff as tiff  # noqa: E402

DATASET_ID = os.environ["DATASET_ID"]
SERIES_ID = "tm_b6_thermal_dn_u8"
NATURAL_RECORD_KIND = "landsat5_tm_c1_l1tp_band6_scene_raster"
SOURCE_FORMAT = "usgs_landsat_c1_l1_geotiff_lzw_predictor2_tiled"
SOURCE_FIELD = "B6 (TM band 6 thermal infrared 10.40-12.50 um calibrated DN, file <product>_B6.TIF)"
FILL = 0
EXPECTED_SCENES = 17
# Degeneracy / decode-correctness bounds, mirrored in verify.sh.
FILL_FRACTION_RANGE = (0.10, 0.60)
MIN_VALID = 1_000_000
MIN_DISTINCT = 16
MAX_COHERENCE = 0.6         # mean |horizontal neighbour diff| (valid pairs) / std
EDGE_MARGIN = 128           # serrated TM footprint ends: zeros allowed only this close to a row's run ends
MAX_CORE_ZERO_ROW_FRACTION = 0.01
MAX_SATURATED_FRACTION = 0.20   # DN 255 / valid
MAX_DN1_FRACTION = 0.20         # DN 1 (QUANTIZE_CAL_MIN) / valid

data_root = Path(os.environ["DATA_ROOT"])
recipe_dir = Path(os.environ["RECIPE_DIR"])
download_dir = data_root / "downloads" / DATASET_ID
scene_dir = download_dir / "scenes"
plan_path = download_dir / "download_plan.tsv"
receipts_path = download_dir / "download_receipts.tsv"
rights_path = download_dir / "rights_receipts.tsv"
filter_dir = data_root / "filtered" / DATASET_ID
index_dir = data_root / "index" / DATASET_ID
out_dir = data_root / "samples" / DATASET_ID / SERIES_ID


def rel(path: Path) -> str:
    return path.relative_to(data_root).as_posix()


def raster_stats(raster: bytes, width: int, height: int) -> dict:
    hist = Counter(raster)
    fill = hist.pop(FILL, 0)
    total = len(raster)
    valid = total - fill
    if valid == 0:
        return {"fill_count": fill, "valid_count": 0}
    vsum = sum(k * c for k, c in hist.items())
    mean = vsum / valid
    std = math.sqrt(sum(c * (k - mean) ** 2 for k, c in hist.items()) / valid)
    entropy = -sum((c / total) * math.log2(c / total) for c in list(hist.values()) + [fill] if c)
    # Horizontal neighbour pairs via a joint histogram of (x[i], x[i+1]),
    # minus the pairs that straddle a row boundary.
    pairs = bytearray(2 * (total - 1))
    pairs[0::2] = raster[:-1]
    pairs[1::2] = raster[1:]
    codes = array.array("H")
    codes.frombytes(bytes(pairs))
    del pairs
    if sys.byteorder != "little":
        codes.byteswap()
    joint = Counter(codes)
    del codes
    for r in range(1, height):
        joint[raster[r * width - 1] | (raster[r * width] << 8)] -= 1
    dsum = dpairs = 0
    for code, c in joint.items():
        a, b = code & 0xFF, code >> 8
        if a and b and c:
            dsum += abs(a - b) * c
            dpairs += c
    coherence = (dsum / dpairs) / std if dpairs and std > 0 else float("inf")
    nonempty = core_zero_rows = 0
    for r in range(height):
        run = raster[r * width:(r + 1) * width].strip(b"\x00")
        if not run:
            continue
        nonempty += 1
        if len(run) > 2 * EDGE_MARGIN and run[EDGE_MARGIN:-EDGE_MARGIN].count(0):
            core_zero_rows += 1
    return {
        "fill_count": fill, "valid_count": valid, "fill_fraction": fill / total,
        "valid_min": min(hist), "valid_max": max(hist), "distinct_valid": len(hist),
        "valid_sum": vsum, "mean": mean, "std": std, "entropy_bits": entropy,
        "saturated_255_count": hist.get(255, 0), "dn1_count": hist.get(1, 0),
        "coherence": coherence, "neighbour_pairs": dpairs,
        "nonempty_rows": nonempty, "core_zero_rows": core_zero_rows,
    }


def check(name: str, s: dict) -> None:
    lo, hi = FILL_FRACTION_RANGE
    if s["valid_count"] < MIN_VALID:
        raise SystemExit(f"{name}: only {s['valid_count']} valid pixels")
    if not lo <= s["fill_fraction"] <= hi:
        raise SystemExit(f"{name}: fill fraction {s['fill_fraction']:.4f} outside {FILL_FRACTION_RANGE}")
    if s["distinct_valid"] < MIN_DISTINCT or s["valid_max"] <= s["valid_min"]:
        raise SystemExit(f"{name}: degenerate ({s['distinct_valid']} distinct valid DN)")
    if s["coherence"] > MAX_COHERENCE:
        raise SystemExit(f"{name}: coherence {s['coherence']:.3f} > {MAX_COHERENCE} (bad decode?)")
    if s["core_zero_rows"] > MAX_CORE_ZERO_ROW_FRACTION * s["nonempty_rows"]:
        raise SystemExit(f"{name}: {s['core_zero_rows']} rows have fill inside the footprint core")
    if s["saturated_255_count"] > MAX_SATURATED_FRACTION * s["valid_count"]:
        raise SystemExit(f"{name}: too many saturated (255) pixels {s['saturated_255_count']}")
    if s["dn1_count"] > MAX_DN1_FRACTION * s["valid_count"]:
        raise SystemExit(f"{name}: too many DN 1 pixels {s['dn1_count']}")


for required in (plan_path, receipts_path, rights_path):
    if not required.is_file():
        raise SystemExit(f"missing {required}; run download.sh first")
if plan_path.read_bytes() != (recipe_dir / "sources.tsv").read_bytes():
    raise SystemExit(f"{plan_path} differs from the pinned sources.tsv; rerun download.sh")
with rights_path.open(encoding="utf-8", newline="") as fh:
    rights = list(csv.DictReader(fh, delimiter="\t"))
for r in rights:
    saved = download_dir / "rights" / r["file"]
    if not saved.is_file() or hashlib.sha256(saved.read_bytes()).hexdigest() != r["sha256"]:
        raise SystemExit(f"rights evidence {r['file']} missing or changed since download")
    print(f"rights ok file={r['file']} kind={r['kind']} url={r['url']}")
if not {r["kind"] for r in rights} & {"usgs", "aws"}:
    raise SystemExit("no grant document among the rights receipts")

with plan_path.open(encoding="utf-8", newline="") as fh:
    plan = list(csv.DictReader(fh, delimiter="\t"))
with receipts_path.open(encoding="utf-8", newline="") as fh:
    receipts = {r["file"]: r for r in csv.DictReader(fh, delimiter="\t")}
if len(plan) != EXPECTED_SCENES:
    raise SystemExit(f"plan has {len(plan)} scenes, expected {EXPECTED_SCENES}")


def read_checked(name: str, size: str, md5: str) -> tuple[bytes, str]:
    path = scene_dir / name
    if not path.is_file():
        raise SystemExit(f"missing source file {path}")
    data = path.read_bytes()
    if len(data) != int(size) or base64.b64encode(hashlib.md5(data).digest()).decode() != md5:
        raise SystemExit(f"{name}: size/md5 differ from the pin")
    sha = hashlib.sha256(data).hexdigest()
    if receipts.get(name, {}).get("sha256") != sha:
        raise SystemExit(f"{name}: sha256 differs from the download receipt")
    return data, sha


if out_dir.exists():
    shutil.rmtree(out_dir)
out_dir.mkdir(parents=True)
filter_dir.mkdir(parents=True, exist_ok=True)
index_dir.mkdir(parents=True, exist_ok=True)

index_rows = []
digests = set()
for row in plan:
    pid, site = row["product_id"], row["site_id"]
    mtl_bytes, mtl_sha = read_checked(f"{pid}_MTL.txt", row["mtl_size"], row["mtl_md5_b64"])
    try:
        meta = mtlmod.check(mtlmod.parse(mtl_bytes.decode("latin-1")), pid)
    except mtlmod.MtlError as exc:
        raise SystemExit(f"{pid}_MTL.txt: {exc}")
    data, b6_sha = read_checked(f"{pid}_B6.TIF", row["b6_size"], row["b6_md5_b64"])
    decode_stats: dict = {}
    try:
        info = tiff.structure(data)
        raster = tiff.decode(data, info, decode_stats)
    except tiff.TiffError as exc:
        raise SystemExit(f"{pid}_B6.TIF: {exc}")
    del data
    width, height = info["width"], info["height"]
    if (height, width) != (meta["thermal_lines"], meta["thermal_samples"]) or \
            (height, width) != (int(row["thermal_lines"]), int(row["thermal_samples"])):
        raise SystemExit(f"{pid}: raster {height}x{width} != MTL/pinned thermal grid")
    s = raster_stats(raster, width, height)
    check(pid, s)
    if s["valid_min"] < meta["quantize_cal_min"] or s["valid_max"] > meta["quantize_cal_max"]:
        raise SystemExit(f"{pid}: valid DN outside QUANTIZE_CAL range")
    digest = hashlib.sha256(raster).hexdigest()
    if digest in digests:
        raise SystemExit(f"{pid}: duplicate raster content")
    digests.add(digest)
    out = out_dir / f"{site}__{pid}_B6.bin"
    out.write_bytes(raster)
    index_rows.append({
        "dataset_id": DATASET_ID,
        "series_id": SERIES_ID,
        "role": "primary",
        "sample_path": rel(out),
        "numeric_kind": "uint",
        "bit_width": 8,
        "endianness": "little",
        "element_size_bytes": 1,
        "sample_size_bytes": len(raster),
        "value_count": len(raster),
        "sample_format": "raw homogeneous uint8 raster, row-major (source TIFF order)",
        "sample_rank": 2,
        "sample_shape": [height, width],
        "sample_axes": ["row_north_to_south", "column_west_to_east"],
        "natural_record_kind": NATURAL_RECORD_KIND,
        "source_format": SOURCE_FORMAT,
        "source_field": SOURCE_FIELD,
        "site_id": site,
        "site_label": row["label"],
        "product_id": pid,
        "wrs_path": meta["wrs_path"],
        "wrs_row": meta["wrs_row"],
        "date_acquired": meta["date_acquired"],
        "scene_center_time": meta["scene_center_time"],
        "cloud_cover": meta["cloud_cover"],
        "sun_elevation": meta["sun_elevation"],
        "utm_zone": meta["utm_zone"],
        "radiance_mult_band_6": meta["radiance_mult_band_6"],
        "radiance_add_band_6": meta["radiance_add_band_6"],
        "k1_constant_band_6": meta["k1_constant_band_6"],
        "k2_constant_band_6": meta["k2_constant_band_6"],
        "fill_value": FILL,
        "fill_count": s["fill_count"],
        "fill_fraction": round(s["fill_fraction"], 6),
        "min": 0 if s["fill_count"] else s["valid_min"],
        "max": s["valid_max"],
        "valid_min": s["valid_min"],
        "valid_max": s["valid_max"],
        "valid_sum": s["valid_sum"],
        "distinct_valid": s["distinct_valid"],
        "saturated_255_count": s["saturated_255_count"],
        "dn1_count": s["dn1_count"],
        "entropy_bits": round(s["entropy_bits"], 4),
        "coherence": round(s["coherence"], 4),
        "core_zero_rows": s["core_zero_rows"],
        "overlong_lzw_tiles": decode_stats.get("overlong_tiles", 0),
        "source_b6_sha256": b6_sha,
        "source_mtl_sha256": mtl_sha,
        "sample_sha256": digest,
    })
    print(f"sample site={site} product={pid} shape={height}x{width} fill={s['fill_fraction']:.3f} "
          f"dn={s['valid_min']}..{s['valid_max']} distinct={s['distinct_valid']} mean={s['mean']:.1f} "
          f"std={s['std']:.2f} coherence={s['coherence']:.3f} sat255={s['saturated_255_count']} "
          f"dn1={s['dn1_count']} core_zero_rows={s['core_zero_rows']} overlong_tiles={decode_stats.get('overlong_tiles', 0)}",
          flush=True)
    del raster

with (index_dir / "samples.jsonl").open("w", encoding="utf-8") as fh:
    for r in index_rows:
        fh.write(json.dumps(r, sort_keys=True) + "\n")
total_bytes = sum(r["sample_size_bytes"] for r in index_rows)
summary = {
    "dataset_id": DATASET_ID, "series_id": SERIES_ID, "sample_count": len(index_rows),
    "total_size_bytes": total_bytes,
    "fill_fraction_overall": sum(r["fill_count"] for r in index_rows) / total_bytes,
    "overlong_lzw_tiles": sum(r["overlong_lzw_tiles"] for r in index_rows),
    "scenes": [{k: r[k] for k in ("site_id", "product_id", "date_acquired", "cloud_cover", "sample_shape",
                                   "fill_fraction", "valid_min", "valid_max", "distinct_valid", "coherence",
                                   "saturated_255_count", "dn1_count", "overlong_lzw_tiles")} for r in index_rows],
}
(filter_dir / "ingest_stats.json").write_text(json.dumps(summary, indent=1) + "\n", encoding="utf-8")
print(f"build summary samples={len(index_rows)} bytes={total_bytes} fill={summary['fill_fraction_overall']:.4f} "
      f"overlong_tiles={summary['overlong_lzw_tiles']}")
PY
echo "[$(date -Is)] build done dataset=$DATASET_ID"
