#!/usr/bin/env bash
# Build one little-endian uint32 response-size sample per complete WorldCup98
# day file, from local downloads only.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="ita_worldcup98_http_response_size_bytes_u32"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID data_root=$DATA_ROOT"

[[ -f "$DOWNLOAD_DIR/SHA256SUMS.observed" ]] || { echo "FATAL: run download.sh first" >&2; exit 1; }
(cd "$DOWNLOAD_DIR" && sha256sum --check --quiet SHA256SUMS.observed) \
  || { echo "FATAL: local files changed since download" >&2; exit 1; }
echo "inputs ok (sha256 as observed at download time)"

python3 -I "$RECIPE_DIR/scripts/build_days.py" \
  --dataset-id "$DATASET_ID" \
  --data-root "$DATA_ROOT" \
  --reference "$RECIPE_DIR/scripts/reference_checks.tsv"

echo "[$(date -Is)] build done dataset=$DATASET_ID"
