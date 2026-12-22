#!/usr/bin/env bash
# Decode the 18 local Guys TOF-MRA members into raw little-endian int16 volumes.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
[[ "$DATA_DIR" = /* ]] || DATA_DIR="$REPO_ROOT/$DATA_DIR"
ID="ixi_guys_philips15t_tof_mra_i16"
LOG_DIR="$DATA_DIR/logs/$ID"

mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start id=$ID"
python3 -I "$RECIPE_DIR/scripts/ixi_mra.py" build --recipe-dir "$RECIPE_DIR" --data-root "$DATA_DIR"
echo "[$(date -Is)] build done id=$ID"
