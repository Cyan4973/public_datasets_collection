#!/usr/bin/env bash
# Independently re-derive every sample from the local downloads (csv module,
# datetime.fromisoformat, regex + decimal.Decimal and struct instead of the
# build fast path) and check bytes, index statistics, the month rules,
# degeneracy and the manifest scope (see scripts/neso_frequency.py verify).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in
  /*) DATA_ROOT="$DATA_DIR" ;;
  *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;;
esac
DATASET_ID="neso_gb_system_frequency_1s_mhz_u16"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"

mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/verify.$RUN_TS.log" "$LOG_DIR/verify.latest.log") 2>&1
echo "[$(date -Is)] verify start dataset=$DATASET_ID"

python3 -I "$RECIPE_DIR/scripts/neso_frequency.py" verify --repo-root "$REPO_ROOT" --data-dir "$DATA_ROOT"

echo "[$(date -Is)] verify done dataset=$DATASET_ID"
