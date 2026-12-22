#!/usr/bin/env bash
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="petrobras_3w_v111_real_well_tpt_pressure_pa_f32"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"

mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/verify.$RUN_TS.log" "$LOG_DIR/verify.latest.log") 2>&1
echo "[$(date -Is)] verify start dataset=$DATASET_ID"

# Independent re-derivation (raw byte split + array('f') conversion) of the
# exclusion set (including same-well overlap_duplicate), every sample's bytes,
# index fields, stored-f32 min/max, non-constancy, duplicate content, no >50%
# same-well timestamp overlap among kept samples, floors, and manifest counts.
python3 -I "$RECIPE_DIR/scripts/petrobras_tpt.py" verify \
  --sources "$RECIPE_DIR/sources.tsv" --data-root "$DATA_ROOT" \
  --manifest "$RECIPE_DIR/manifest.toml"

echo "[$(date -Is)] verify done dataset=$DATASET_ID"
