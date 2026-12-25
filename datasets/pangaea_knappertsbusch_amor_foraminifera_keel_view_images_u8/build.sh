#!/usr/bin/env bash
# Build from local files only: re-check the PANGAEA table and archive pins, then write each
# AMOR/IMAQ-written 640x480 keel-view TIFF strip raster as one raw uint8 sample.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="pangaea_knappertsbusch_amor_foraminifera_keel_view_images_u8"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
TOOL="$RECIPE_DIR/scripts/amor.py"
SELECTION="$RECIPE_DIR/scripts/selection.tsv"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID data_root=$DATA_ROOT"

python3 -I "$TOOL" selftest
python3 -I "$TOOL" table --table "$DOWNLOAD_DIR/PANGAEA.855899.tab" --selection "$SELECTION"
[[ -s "$DOWNLOAD_DIR/SHA256SUMS" ]] || { echo "missing SHA256SUMS; run download.sh" >&2; exit 1; }
[[ "$(wc -l < "$DOWNLOAD_DIR/SHA256SUMS")" -eq 35 ]] || { echo "SHA256SUMS must list 35 archives" >&2; exit 1; }
(cd "$DOWNLOAD_DIR" && sha256sum -c --quiet SHA256SUMS)
# Whole-file SHA-256 pins from scripts/selection.tsv (independent of the SHA256SUMS download.sh writes).
PINS="$(awk -F'\t' 'NR==1 {for (i = 1; i <= NF; i++) col[$i] = i; next} {print $col["sha256"] "  " $col["zip_name"]}' "$SELECTION")"
[[ "$(grep -cE '^[0-9a-f]{64}  ' <<<"$PINS")" -eq 35 ]] || { echo "selection.tsv must pin 35 whole-file sha256 values" >&2; exit 1; }
(cd "$DOWNLOAD_DIR" && sha256sum -c --quiet <<<"$PINS")
python3 -I "$RECIPE_DIR/scripts/build_samples.py" "$DATA_ROOT" "$SELECTION"
echo "[$(date -Is)] build done dataset=$DATASET_ID"
