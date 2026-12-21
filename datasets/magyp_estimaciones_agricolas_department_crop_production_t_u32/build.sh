#!/usr/bin/env bash
# Build one little-endian uint32 produccion_tm sample per crop campaign from
# the local pinned MAGyP CSV. Local files only.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="magyp_estimaciones_agricolas_department_crop_production_t_u32"
CSV="$DATA_ROOT/downloads/$DATASET_ID/estimaciones-agricolas-2026-03.csv"
CSV_SHA256="7a47a6d356258a69ce0010031f9b2f45ea4c873901d8f812c7c394d9946f9395"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID"

[ -f "$CSV" ] || { echo "FATAL: missing $CSV; run download.sh" >&2; exit 1; }
[ "$(sha256sum "$CSV" | cut -d' ' -f1)" = "$CSV_SHA256" ] || { echo "FATAL: SHA-256 mismatch for $CSV" >&2; exit 1; }
echo "sha256_pin=verified"

python3 -I "$RECIPE_DIR/scripts/build_magyp.py" --csv "$CSV" --data-root "$DATA_ROOT"

echo "[$(date -Is)] build done dataset=$DATASET_ID"
