#!/usr/bin/env bash
# Independently re-derive every sample: re-check pinned sizes/SHA-256, decode
# each .Z with the pure-Python LZW decoder (build uses the gzip CLI), confirm
# blocks 1/4 and 2/5 look like the dropped 'time'/'satid' variables, compare
# blocks 0 and 3 byte-for-byte with the samples, recount codes with a
# different counter under the same policy (255 kept and counted, <= 5%; zero
# share 50-99%; rain present; >= 60 distinct codes), and check index rows,
# duplicates, family-level distinct codes and manifest totals.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in
  /*) DATA_ROOT="$DATA_DIR" ;;
  *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;;
esac
DATASET_ID="noaa_cpc_cmorph_8km_30min_precip_rate_codes_u8"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/verify.$RUN_TS.log" "$LOG_DIR/verify.latest.log") 2>&1
echo "[$(date -Is)] verify start dataset=$DATASET_ID data_root=$DATA_ROOT"

export PYTHONDONTWRITEBYTECODE=1
python3 -I "$RECIPE_DIR/scripts/cmorph.py" verify \
  --sources "$RECIPE_DIR/sources.tsv" \
  --downloads "$DATA_ROOT/downloads/$DATASET_ID" \
  --data-root "$DATA_ROOT" \
  --manifest "$RECIPE_DIR/manifest.toml"

echo "[$(date -Is)] verify done dataset=$DATASET_ID"
