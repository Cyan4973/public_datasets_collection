#!/usr/bin/env bash
# Split the 18 local 10 MiB dolma2 token prefixes into one little-endian uint32
# sample per EOS-delimited peS2o full-text paper (EOS not kept; trailing
# partial paper, papers under 1,000 tokens and exact duplicates dropped).
# Local files only.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="olmo_pes2o_dolma2_token_ids_u32"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
DL="$DATA_ROOT/downloads/$DATASET_ID"

mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID"

python3 -I "$RECIPE_DIR/scripts/pes2o_tokens.py" selftest
if [ -f "$DL/prefixes.sha256" ]; then
  ( cd "$DL" && sha256sum --check --quiet prefixes.sha256 )
  echo "prefix_checksums_ok"
else
  echo "FATAL: $DL/prefixes.sha256 missing; run download.sh" >&2
  exit 1
fi
python3 -I "$RECIPE_DIR/scripts/pes2o_tokens.py" build --data-root "$DATA_ROOT" --recipe "$RECIPE_DIR"
echo "[$(date -Is)] build done dataset=$DATASET_ID"
