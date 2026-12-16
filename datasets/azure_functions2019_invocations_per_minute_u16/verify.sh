#!/usr/bin/env bash
# Independently re-derive every function-day sample from the local archive and
# check bytes, index, stats, skip lists, manifest totals and the skip policy.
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
exec > >(tee "$LOG_DIR/verify.$RUN_TS.log" "$LOG_DIR/verify.latest.log") 2>&1
echo "[$(date -Is)] verify start dataset=$DATASET_ID data_root=$DATA_ROOT"

SRC="$DOWNLOAD_DIR/azurefunctions_dataset2019_azurefunctions-dataset2019.tar.xz"
printf '%s  %s\n' aff8b3ca7240a41a109e4ee598e0a96e45fcb92e7b8395ac19cb3748cd260d89 "$SRC" \
  | sha256sum --check --quiet || { echo "VERIFY FAILED: source checksum mismatch" >&2; exit 1; }

python3 -I "$RECIPE_DIR/scripts/verify_invocations.py" \
  --dataset-id "$DATASET_ID" \
  --data-root "$DATA_ROOT" \
  --source "$SRC" \
  --manifest "$RECIPE_DIR/manifest.toml" \
  --first-day 1 \
  --last-day 3 \
  --max-mode-share-percent 99 \
  --expect-invocation-files 14 \
  --min-samples 20000

echo "[$(date -Is)] verify done dataset=$DATASET_ID"
