#!/usr/bin/env bash
# Decode the downloaded RADARSAT-1 SWB GRF COGs (local files only): only the
# full-resolution IFD0 of each scene, TIFF-LZW per 512 x 512 tile, tile
# padding cropped to ImageWidth x ImageLength, and write the 8-bit ASF
# amplitude DN unchanged as raw uint8, one sample per scene, row-major in the
# stored (radar ground-range) order with the zero no-data border in place.
set -euo pipefail
REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="aws_radarsat1_asf_swb_arctic_seaice_scansar_amplitude_u8"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID"
export DATA_ROOT RECIPE_DIR DATASET_ID
export PYTHONDONTWRITEBYTECODE=1
python3 "$RECIPE_DIR/scripts/rs1_cog.py" selftest

python3 - <<'PY'
from __future__ import annotations

import csv
import hashlib
import json
import math
import os
import shutil
import sys
import time
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(os.environ["RECIPE_DIR"]) / "scripts"))
import rs1_cog as cog  # noqa: E402

DATASET_ID = os.environ["DATASET_ID"]
SERIES_ID = "swb_hh_amplitude_dn_u8"
NATURAL_RECORD_KIND = "radarsat1_asf_scansar_wide_b_grf_scene_raster"
SOURCE_FORMAT = "radarsat1_asf_l1_grf_cloud_optimized_geotiff_lzw_tiled"
SOURCE_FIELD = "IFD0 band 1 (full-resolution 50 m ScanSAR Wide B HH detected amplitude, ASF 8-bit product DN)"
EXPECTED_SCENES = 8
WIDTH = HEIGHT = 11000
# Degeneracy / decode-sanity bounds, mirrored in verify.sh.
ZERO_FRACTION_RANGE = (0.02, 0.60)   # zero = no-data canvas border (plus rare true 0 DN)
MIN_NONZERO = 50_000_000
MIN_DISTINCT = 64
MAX_SAT255_FRACTION = 0.02
CORE_BOX = (0.25, 0.75)              # central canvas box (rows and columns)
MAX_CORE_ZERO_FRACTION = 0.01
MAX_ROUGHNESS = 1.3                  # mean |horizontal neighbour diff| / std, nonzero pairs
ROW_STRIDE = 16                      # build samples rows 0, 16, 32, ...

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


def stats(r: bytes | bytearray) -> dict:
    hist = Counter(r)
    zeros = hist.pop(0, 0)
    total = len(r)
    nz = total - zeros
    s = {"zero_count": zeros, "nonzero_count": nz, "zero_fraction": zeros / total}
    if not nz:
        return s
    vsum = sum(k * c for k, c in hist.items())
    mean = vsum / nz
    var = sum(c * (k - mean) ** 2 for k, c in hist.items()) / nz
    ent = -sum((c / total) * math.log2(c / total) for c in list(hist.values()) + [zeros] if c)
    # central box zeros
    r0, r1 = int(HEIGHT * CORE_BOX[0]), int(HEIGHT * CORE_BOX[1])
    c0, c1 = int(WIDTH * CORE_BOX[0]), int(WIDTH * CORE_BOX[1])
    core_zero = sum(r[y * WIDTH + c0:y * WIDTH + c1].count(0) for y in range(r0, r1))
    core_total = (r1 - r0) * (c1 - c0)
    # horizontal roughness on sampled rows
    dsum = dn = 0
    for y in range(0, HEIGHT, ROW_STRIDE):
        row = r[y * WIDTH:(y + 1) * WIDTH]
        prev = row[0]
        for cur in row[1:]:
            if cur and prev:
                dsum += abs(cur - prev)
                dn += 1
            prev = cur
    std = math.sqrt(var)
    allzero_rows = sum(1 for y in range(HEIGHT) if not r[y * WIDTH:(y + 1) * WIDTH].strip(b"\x00"))
    s.update({
        "nonzero_min": min(hist), "nonzero_max": max(hist), "distinct_nonzero": len(hist),
        "nonzero_sum": vsum, "mean_nonzero": mean, "std_nonzero": std, "entropy_bits": ent,
        "sat255_count": hist.get(255, 0), "core_zero_count": core_zero,
        "core_zero_fraction": core_zero / core_total,
        "roughness": (dsum / dn) / std if dn and std > 0 else float("inf"),
        "allzero_rows": allzero_rows,
    })
    return s


def check(name: str, s: dict) -> None:
    lo, hi = ZERO_FRACTION_RANGE
    if s["nonzero_count"] < MIN_NONZERO:
        raise SystemExit(f"{name}: only {s['nonzero_count']} nonzero pixels")
    if not lo <= s["zero_fraction"] <= hi:
        raise SystemExit(f"{name}: zero fraction {s['zero_fraction']:.4f} outside {ZERO_FRACTION_RANGE}")
    if s["distinct_nonzero"] < MIN_DISTINCT or s["nonzero_max"] <= s["nonzero_min"]:
        raise SystemExit(f"{name}: degenerate ({s['distinct_nonzero']} distinct nonzero DN)")
    if s["sat255_count"] > MAX_SAT255_FRACTION * s["nonzero_count"]:
        raise SystemExit(f"{name}: {s['sat255_count']} saturated (255) pixels")
    if s["core_zero_fraction"] > MAX_CORE_ZERO_FRACTION:
        raise SystemExit(f"{name}: central box zero fraction {s['core_zero_fraction']:.4f} (missing data?)")
    if s["roughness"] > MAX_ROUGHNESS:
        raise SystemExit(f"{name}: roughness {s['roughness']:.3f} > {MAX_ROUGHNESS} (bad decode?)")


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
if {r["kind"] for r in rights} != {"registry", "ogl"}:
    raise SystemExit("rights receipts must contain the registry entry and the OGL-Canada text")

with plan_path.open(encoding="utf-8", newline="") as fh:
    plan = list(csv.DictReader(fh, delimiter="\t"))
with receipts_path.open(encoding="utf-8", newline="") as fh:
    receipts = {r["scene_id"]: r for r in csv.DictReader(fh, delimiter="\t")}
if len(plan) != EXPECTED_SCENES:
    raise SystemExit(f"plan has {len(plan)} scenes, expected {EXPECTED_SCENES}")

if out_dir.exists():
    shutil.rmtree(out_dir)
out_dir.mkdir(parents=True)
filter_dir.mkdir(parents=True, exist_ok=True)
index_dir.mkdir(parents=True, exist_ok=True)

rows = []
digests = set()
for p in plan:
    sid = p["scene_id"]
    src = scene_dir / Path(p["key"]).name
    data = src.read_bytes()
    if len(data) != int(p["size_bytes"]):
        raise SystemExit(f"{sid}: size differs from the pin")
    src_sha = hashlib.sha256(data).hexdigest()
    if receipts.get(sid, {}).get("sha256") != src_sha:
        raise SystemExit(f"{sid}: sha256 differs from the download receipt")
    if hashlib.sha256(data[:65536]).hexdigest() != p["header_sha256_64k"]:
        raise SystemExit(f"{sid}: header sha256 differs from the pin")
    t0 = time.time()
    try:
        info = cog.scene_info(data)
        raster = cog.decode_ifd0(data, info)
    except cog.TiffError as exc:
        raise SystemExit(f"{sid}: {exc}")
    del data
    if (info["width"], info["height"]) != (WIDTH, HEIGHT) or len(raster) != WIDTH * HEIGHT:
        raise SystemExit(f"{sid}: canvas {info['width']}x{info['height']}")
    t_dec = time.time() - t0
    s = stats(raster)
    check(sid, s)
    digest = hashlib.sha256(raster).hexdigest()
    if digest in digests:
        raise SystemExit(f"{sid}: duplicate raster content")
    digests.add(digest)
    out = out_dir / f"{sid}.bin"
    out.write_bytes(raster)
    md = info["metadata"]
    rows.append({
        "dataset_id": DATASET_ID, "series_id": SERIES_ID, "role": "primary",
        "sample_path": rel(out), "numeric_kind": "uint", "bit_width": 8, "endianness": "little",
        "element_size_bytes": 1, "sample_size_bytes": len(raster), "value_count": len(raster),
        "sample_format": "raw homogeneous uint8 raster, row-major (stored COG IFD0 order)",
        "sample_rank": 2, "sample_shape": [HEIGHT, WIDTH],
        "sample_axes": ["image_line", "image_pixel"],
        "natural_record_kind": NATURAL_RECORD_KIND, "source_format": SOURCE_FORMAT, "source_field": SOURCE_FIELD,
        "scene_id": sid, "source_key": p["key"], "source_etag": p["etag"], "source_sha256": src_sha,
        "orbit": int(p["orbit"]), "frame": int(p["frame"]), "acq_date": p["acq_date"], "acq_time": p["acq_time"],
        "orbit_direction": p["orbit_direction"], "scene_centre": p["scene_centre"],
        "gcp_corners_lon_lat": [[g[2], g[3]] for g in info["gcps"]],
        "gcp_centre_lat": round(info["gcp_centre_lat"], 4),
        "ceos_inc_angle": md.get("CEOS_INC_ANGLE"), "ceos_platform_heading": md.get("CEOS_PLATFORM_HEADING"),
        "ceos_sensor_id": md.get("CEOS_SENSOR_ID"), "ceos_facility": md.get("CEOS_FACILITY"),
        "pixel_spacing_m": 50.0, "line_spacing_m": 50.0,
        "ifd_count": info["ifd_count"], "zero_count_tiles": info["zero_count_tiles"],
        "min": 0 if s["zero_count"] else s["nonzero_min"], "max": s["nonzero_max"],
        "zero_count": s["zero_count"], "zero_fraction": round(s["zero_fraction"], 6),
        "nonzero_min": s["nonzero_min"], "nonzero_max": s["nonzero_max"], "nonzero_sum": s["nonzero_sum"],
        "distinct_nonzero": s["distinct_nonzero"], "sat255_count": s["sat255_count"],
        "core_zero_count": s["core_zero_count"], "allzero_rows": s["allzero_rows"],
        "mean_nonzero": round(s["mean_nonzero"], 4), "std_nonzero": round(s["std_nonzero"], 4),
        "entropy_bits": round(s["entropy_bits"], 4), "roughness": round(s["roughness"], 4),
        "sample_sha256": digest,
    })
    print(f"sample {sid} decode_s={t_dec:.1f} zero={s['zero_fraction']:.4f} dn={s['nonzero_min']}..{s['nonzero_max']} "
          f"distinct={s['distinct_nonzero']} mean={s['mean_nonzero']:.2f} std={s['std_nonzero']:.2f} "
          f"H={s['entropy_bits']:.3f} rough={s['roughness']:.3f} core_zero={s['core_zero_fraction']:.5f} "
          f"sat255={s['sat255_count']} allzero_rows={s['allzero_rows']}", flush=True)
    del raster

with (index_dir / "samples.jsonl").open("w", encoding="utf-8") as fh:
    for r in rows:
        fh.write(json.dumps(r, sort_keys=True) + "\n")
total = sum(r["sample_size_bytes"] for r in rows)
summary = {
    "dataset_id": DATASET_ID, "series_id": SERIES_ID, "sample_count": len(rows), "total_size_bytes": total,
    "zero_fraction_overall": sum(r["zero_count"] for r in rows) / total,
    "scenes": [{k: r[k] for k in ("scene_id", "acq_date", "scene_centre", "zero_fraction", "nonzero_min",
                                   "nonzero_max", "distinct_nonzero", "mean_nonzero", "std_nonzero",
                                   "entropy_bits", "roughness")} for r in rows],
}
(filter_dir / "ingest_stats.json").write_text(json.dumps(summary, indent=1) + "\n", encoding="utf-8")
print(f"build summary samples={len(rows)} bytes={total} zero_overall={summary['zero_fraction_overall']:.4f}")
PY
echo "[$(date -Is)] build done dataset=$DATASET_ID"
