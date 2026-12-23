#!/usr/bin/env bash
# Local-only build: stream the 640 MiB GSE92742 Level-1 tarball prefix, keep
# complete LXB (FCS 3.0) members, and emit each well's CL1 and RP1ATT event
# columns as little-endian uint16 samples.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="ncbi_geo_gse92742_l1000_flexmap3d_bead_event_adc_u16"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"

mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID"

python3 -I "$RECIPE_DIR/scripts/l1000_lxb.py" selftest
python3 -I "$RECIPE_DIR/scripts/l1000_lxb.py" build \
  --prefix "$DOWNLOAD_DIR/GSE92742_Broad_LINCS_Level1_LXB.prefix_0-671088639.tar.gz" \
  --inst-info "$DOWNLOAD_DIR/GSE92742_Broad_LINCS_inst_info.txt.gz" \
  --samples-dir "$DATA_ROOT/samples/$DATASET_ID" \
  --index "$DATA_ROOT/index/$DATASET_ID/samples.jsonl" \
  --stats "$DATA_ROOT/filtered/$DATASET_ID/ingest_stats.json" \
  --data-root "$DATA_ROOT"

echo "[$(date -Is)] build done dataset=$DATASET_ID"
