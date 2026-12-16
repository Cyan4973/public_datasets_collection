#!/usr/bin/env bash
# Build one little-endian uint16 sample (1,440 per-minute invocation counts)
# per function-day row of invocations_per_function_md.anon.d01..d03.csv from
# the locally downloaded Azure Functions Trace 2019 archive only.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="azure_functions2019_invocations_per_minute_u16"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID data_root=$DATA_ROOT"

SRC="$DOWNLOAD_DIR/azurefunctions_dataset2019_azurefunctions-dataset2019.tar.xz"
[[ -f "$SRC" ]] || { echo "FATAL: missing $SRC (run download.sh first)" >&2; exit 1; }
[[ "$(stat -c %s "$SRC")" == 142968140 ]] || { echo "FATAL: size mismatch for $SRC" >&2; exit 1; }
printf '%s  %s\n' aff8b3ca7240a41a109e4ee598e0a96e45fcb92e7b8395ac19cb3748cd260d89 "$SRC" \
  | sha256sum --check --status || { echo "FATAL: sha256 mismatch for $SRC" >&2; exit 1; }
echo "inputs ok"

# Contiguous block of days d01..d03 (of 14); one sample per function-day row.
python3 -I "$RECIPE_DIR/scripts/build_invocations.py" \
  --dataset-id "$DATASET_ID" \
  --data-root "$DATA_ROOT" \
  --source "$SRC" \
  --first-day 1 \
  --last-day 3 \
  --max-mode-share-percent 99 \
  --expect-invocation-files 14

echo "[$(date -Is)] build done dataset=$DATASET_ID"
