#!/usr/bin/env bash
# Independently re-check every kept sample against the shuffled chunk bytes of
# its source lqsf.nc (creation-order link lookup, streaming inflate, byte-lane
# comparison; no code shared with lqsf.py beyond the h5lite metadata walk),
# re-apply the per-month content rule (rejected rank-1 candidates are
# re-decoded and must really fail it), recompute the word statistics, and
# check index rows, build summary and manifest totals.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="mpc_sentinel3_olci_lfr_lqsf_flag_word_u32"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/verify.$RUN_TS.log" "$LOG_DIR/verify.latest.log") 2>&1
echo "[$(date -Is)] verify start dataset=$DATASET_ID data_root=$DATA_ROOT"
export PYTHONDONTWRITEBYTECODE=1

python3 "$RECIPE_DIR/scripts/verify_lqsf.py" --data-root "$DATA_ROOT" --manifest "$RECIPE_DIR/manifest.toml"

echo "[$(date -Is)] verify done dataset=$DATASET_ID"
