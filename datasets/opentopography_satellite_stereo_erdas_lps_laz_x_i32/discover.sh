#!/usr/bin/env bash
# Documentation of how sources.tsv / excluded.tsv were resolved (2026-12-24).
# Not run by download.sh.
#
# Scope: a bucket-wide header scan of the anonymous OpenTopography Community
# DataSpace bucket (all 293 top-level OTDS prefixes; one header per dataset,
# then every file of each dataset whose header says ERDAS IMAGINE) found
# ERDAS-generated point clouds only in the 15 datasets listed below. This
# script re-lists those 15 'pointcloud/' prefixes (ListObjectsV2, one page,
# IsTruncated=false), fetches a 4 KiB header range of every .laz/.las key,
# selects files (scripts/resolve_sources.py select), fetches the chunk-table
# tail range of every selected LAZ file and pins the per-file facts
# (scripts/resolve_sources.py pin). About 0.3 MB of transfer.
# Writes to a scratch dir; compare with the committed files before replacing.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
OUT="${1:-/tmp/autocollect/opentopography_satellite_stereo_erdas_lps_laz_x_i32/discover}"
BASE="https://opentopography.s3.sdsc.edu/dataspace/"
DATASETS=(
  # the seven CC BY 4.0 'Point clouds derived from satellite imagery' datasets
  OTDS.082023.32646.1 OTDS.082023.32643.6 OTDS.082023.32643.7 OTDS.092023.32638.1
  OTDS.102023.32649.1 OTDS.082023.32643.5 OTDS.072023.32641.1
  # other ERDAS-generated point clouds in the bucket (all excluded; see excluded.tsv)
  OTDS.092023.32635.1 OTDS.092023.32649.1 OTDS.102023.32640.2 OTDS.102023.32640.3
  OTDS.042022.32644.1 OTDS.022019.32637.1 OTDS.022019.32637.2 OTDS.022019.32637.4
)
mkdir -p "$OUT/list" "$OUT/hdr" "$OUT/tail"
for ds in "${DATASETS[@]}"; do
  curl -fsS --max-time 120 -o "$OUT/list/$ds.xml" \
    "https://opentopography.s3.sdsc.edu/dataspace?list-type=2&prefix=$ds/pointcloud/&max-keys=1000"
done
python3 -I "$RECIPE_DIR/scripts/resolve_sources.py" keys "$OUT"/list/*.xml > "$OUT/keys.tsv"
while IFS=$'\t' read -r key _size _lm; do
  curl -fsS --max-time 60 -r 0-4095 -o "$OUT/hdr/${key##*/}.head" "$BASE$key"
done < "$OUT/keys.tsv"
python3 -I "$RECIPE_DIR/scripts/resolve_sources.py" select "$OUT/keys.tsv" "$OUT/hdr" \
  "$REPO_ROOT/tools/laz" "$OUT"
while IFS=$'\t' read -r key size tp; do
  [[ -n "$tp" ]] || continue  # uncompressed LAS: no chunk table
  curl -fsS --max-time 60 -r "$tp-$((size - 1))" -o "$OUT/tail/${key##*/}.tail" "$BASE$key"
done < "$OUT/selected.tsv"
python3 -I "$RECIPE_DIR/scripts/resolve_sources.py" pin "$OUT/keys.tsv" "$OUT/hdr" "$OUT/tail" \
  "$REPO_ROOT/tools/laz" "$OUT"
for f in sources.tsv excluded.tsv; do
  diff -q "$OUT/$f" "$RECIPE_DIR/$f" && echo "$f unchanged"
done
