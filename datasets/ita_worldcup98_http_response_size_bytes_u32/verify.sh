#!/usr/bin/env bash
# Independently re-derive every day sample from the local gzip logs and check
# bytes, publisher checklog numbers, index, manifest totals, NO_SIZE policy and
# degeneracy.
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
exec > >(tee "$LOG_DIR/verify.$RUN_TS.log" "$LOG_DIR/verify.latest.log") 2>&1
echo "[$(date -Is)] verify start dataset=$DATASET_ID data_root=$DATA_ROOT"

(cd "$DOWNLOAD_DIR" && sha256sum --check --quiet SHA256SUMS.observed) \
  || { echo "VERIFY FAILED: source files changed since download" >&2; exit 1; }

python3 -I "$RECIPE_DIR/scripts/verify_days.py" \
  --dataset-id "$DATASET_ID" \
  --data-root "$DATA_ROOT" \
  --reference "$RECIPE_DIR/scripts/reference_checks.tsv" \
  --manifest "$RECIPE_DIR/manifest.toml"

echo "[$(date -Is)] verify done dataset=$DATASET_ID"
