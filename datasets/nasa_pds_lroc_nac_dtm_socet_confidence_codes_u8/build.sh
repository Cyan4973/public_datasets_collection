#!/usr/bin/env bash
# Build: local files only. Self-tests the PDS3 parser, then for every site in sources.tsv
# re-checks size + md5, the PDS3 label layout, product version and README code table,
# slices the image records out of NAC_DTM_<SITE>_CONF.IMG unchanged (label dropped),
# applies the code-table / fill screens and writes one raw uint8 raster per site,
# the sample index and filtered/<id>/ingest_stats.json.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="nasa_pds_lroc_nac_dtm_socet_confidence_codes_u8"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"

mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID data_root=$DATA_ROOT"

[[ -f "$DATA_ROOT/downloads/$DATASET_ID/download_plan.tsv" ]] \
  || { echo "download_plan.tsv missing: run download.sh first" >&2; exit 1; }
python3 -I "$RECIPE_DIR/scripts/lroc_conf.py" selftest
python3 -I "$RECIPE_DIR/scripts/lroc_conf.py" build --data-root "$DATA_ROOT" --recipe-dir "$RECIPE_DIR"

echo "[$(date -Is)] build done dataset=$DATASET_ID"
