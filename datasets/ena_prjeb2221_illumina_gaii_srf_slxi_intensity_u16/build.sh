#!/usr/bin/env bash
# Build int16 Illumina GA II SLXI intensity samples (one per whole tile) from
# the local SRF prefixes fetched by download.sh. Local files only.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in
  /*) DATA_ROOT="$DATA_DIR" ;;
  *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;;
esac
DATASET_ID="ena_prjeb2221_illumina_gaii_srf_slxi_intensity_u16"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
SCRIPTS="$RECIPE_DIR/scripts"
WORKERS="${WORKERS:-16}"

mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID workers=$WORKERS"

# 1. decoder self-test against the independent synthetic encoder
python3 -I "$SCRIPTS/selftest_ztr.py" 20261216 12

# 2. re-validate every local prefix (length, block chain, pinned tiles, sha256 pins)
while IFS=$'\t' read -r run sfile size md5 url lane end tiles ndbh; do
  case "$run" in "#"*|"") continue ;; esac
  f="$DATA_ROOT/downloads/$DATASET_ID/prefixes/$run.srf.prefix"
  [ -s "$f" ] || { echo "missing $f; run download.sh first" >&2; exit 1; }
  python3 -I "$SCRIPTS/check_prefix.py" "$f" "$run" "$RECIPE_DIR/tiles.tsv" "$RECIPE_DIR/prefix_sha256.tsv" | head -1
done < "$RECIPE_DIR/tiles.tsv"

# 3. decode and write samples + index
python3 -I "$SCRIPTS/build_samples.py" "$DATA_ROOT" "$DATASET_ID" "$RECIPE_DIR/tiles.tsv" "$WORKERS"
echo "[$(date -Is)] build done"
