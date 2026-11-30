#!/usr/bin/env bash
# Build per-whitebox uint32 webget bytes_sec samples from the local archive only.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="fcc_mba_samknows_webget_throughput_u32"
ARCHIVE="$DATA_ROOT/downloads/$DATASET_ID/data-raw-2023-jan.tar.gz"
MARKER="$DATA_ROOT/downloads/$DATASET_ID/archive_validation.json"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID"

[ -f "$ARCHIVE" ] || { echo "FATAL: missing $ARCHIVE; run download.sh first" >&2; exit 1; }
[ "$(wc -c < "$ARCHIVE" | tr -d ' ')" = "2106228474" ] || { echo "FATAL: archive size mismatch" >&2; exit 1; }
[ -s "$MARKER" ] || { echo "FATAL: archive not validated by download.sh" >&2; exit 1; }

python3 -I "$RECIPE_DIR/scripts/build_webget.py" \
  --archive "$ARCHIVE" --member "202301/curr_webget.csv" --data-root "$DATA_ROOT"

echo "[$(date -Is)] build done dataset=$DATASET_ID"
