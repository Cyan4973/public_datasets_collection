#!/usr/bin/env bash
# Build per-submit-month uint32 samples of the Slurm requested wall-clock
# limit (wallclock_req) and measured run time (run_time), integer seconds,
# from the locally downloaded NREL Eagle job trace.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="nrel_oedi_eagle_hpc_job_wallclock_runtime_s_u32"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
CSV_BZ2="$DATA_ROOT/downloads/$DATASET_ID/eagle_data.csv.bz2"
CSV_BYTES=115605724

mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID"

[[ -f "$CSV_BZ2" ]] || { echo "FATAL: missing $CSV_BZ2; run download.sh first" >&2; exit 1; }
[[ "$(stat -c %s "$CSV_BZ2")" == "$CSV_BYTES" ]] || { echo "FATAL: $CSV_BZ2 size mismatch" >&2; exit 1; }

python3 -I "$RECIPE_DIR/scripts/build_eagle.py" --csv-bz2 "$CSV_BZ2" --data-root "$DATA_ROOT"

echo "[$(date -Is)] build done dataset=$DATASET_ID"
