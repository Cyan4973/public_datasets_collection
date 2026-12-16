#!/usr/bin/env bash
# Build one raw little-endian int64 ReceivedSvTimeNanos sample per GnssLogger
# session log from the locally downloaded ZIP member ranges (local files only).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="tuwien_pixel_gnsslogger_raw_received_sv_time_nanos_i64"
MEMBER_DIR="$DATA_ROOT/downloads/$DATASET_ID/members"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"

mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID"

if [ ! -d "$MEMBER_DIR" ]; then
  echo "FATAL: missing $MEMBER_DIR; run download.sh first" >&2
  exit 1
fi

python3 -I "$RECIPE_DIR/scripts/build_samples.py" \
  --table "$RECIPE_DIR/members.tsv" \
  --members-dir "$MEMBER_DIR" \
  --data-root "$DATA_ROOT"

echo "[$(date -Is)] build done dataset=$DATASET_ID"
