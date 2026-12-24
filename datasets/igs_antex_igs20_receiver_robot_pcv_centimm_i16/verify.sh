#!/usr/bin/env bash
# Independently re-derive every sample from the local ANTEX file with a
# regex/token + Decimal parser (different code path from build), compare
# byte-exactly, and check index fields, manifest totals and degeneracy.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
DATASET_ID="igs_antex_igs20_receiver_robot_pcv_centimm_i16"
LOG_DIR="$REPO_ROOT/$DATA_DIR/logs/$DATASET_ID"
ATX="$REPO_ROOT/$DATA_DIR/downloads/$DATASET_ID/igs20_2447.atx.gz"

mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/verify.$RUN_TS.log" "$LOG_DIR/verify.latest.log") 2>&1
echo "[$(date -Is)] verify start dataset=$DATASET_ID"

python3 -I "$RECIPE_DIR/scripts/verify_antex.py" \
  --repo-root "$REPO_ROOT" --data-dir "$DATA_DIR" \
  --atx "$ATX" --manifest "$RECIPE_DIR/manifest.toml"

echo "[$(date -Is)] verify done dataset=$DATASET_ID"
