#!/usr/bin/env bash
# Build: from local files only, decode the 7 pinned KCC LASM BMPs to raw uint8 pixel matrices
# (palette not applied - it is the identity grey ramp; row padding stripped; rows top-down).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="pangaea_kcc_colle_gnifetti_lasm_ice_microstructure_u8"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
TOOL="$RECIPE_DIR/scripts/lasm_bmp.py"
SELECTION="$RECIPE_DIR/scripts/selection.tsv"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID data_root=$DATA_ROOT"

python3 -I "$TOOL" selftest
python3 -I "$TOOL" table --table "$DOWNLOAD_DIR/PANGAEA.864227.tab" --selection "$SELECTION"
[[ -s "$DOWNLOAD_DIR/SHA256SUMS" ]] || { echo "missing SHA256SUMS; run download.sh" >&2; exit 1; }
[[ "$(wc -l < "$DOWNLOAD_DIR/SHA256SUMS")" -eq 7 ]] || { echo "SHA256SUMS must list 7 files" >&2; exit 1; }
(cd "$DOWNLOAD_DIR" && sha256sum -c --quiet SHA256SUMS)
python3 -I "$RECIPE_DIR/scripts/build_samples.py" "$DATA_ROOT" "$SELECTION"
echo "[$(date -Is)] build done dataset=$DATASET_ID"
