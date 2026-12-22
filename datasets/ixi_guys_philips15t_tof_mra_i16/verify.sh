#!/usr/bin/env bash
# Independently re-derive every sample from the local gzip members and check
# bytes, index fields, geometry, value range and manifest totals.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
[[ "$DATA_DIR" = /* ]] || DATA_DIR="$REPO_ROOT/$DATA_DIR"
ID="ixi_guys_philips15t_tof_mra_i16"
LOG_DIR="$DATA_DIR/logs/$ID"

mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/verify.$RUN_TS.log" "$LOG_DIR/verify.latest.log") 2>&1
echo "[$(date -Is)] verify start id=$ID"
python3 -I "$RECIPE_DIR/scripts/ixi_mra.py" verify --recipe-dir "$RECIPE_DIR" --data-root "$DATA_DIR"
echo "[$(date -Is)] verify done id=$ID"
