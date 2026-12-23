#!/usr/bin/env bash
# Independently re-derive every frame-buffer-used segment from the local CSV and
# check bytes, index, dropped list, stats, manifest totals and the policy.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="hf_acmetrace_kalos_dcgm_fb_used_mib_u32"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/verify.$RUN_TS.log" "$LOG_DIR/verify.latest.log") 2>&1
echo "[$(date -Is)] verify start dataset=$DATASET_ID data_root=$DATA_ROOT"

SRC="$DOWNLOAD_DIR/FB_USED.csv"
printf '%s  %s\n' 59d90dc68a17eab03cba32453d26959b209c88ef394642c555200c5d8f26de3b "$SRC" \
  | sha256sum --check --quiet || { echo "VERIFY FAILED: source checksum mismatch" >&2; exit 1; }
grep -q "Creative Commons Attribution 4.0 International Public License" "$DOWNLOAD_DIR/LICENSE.txt" \
  || { echo "VERIFY FAILED: LICENSE.txt missing or not CC BY 4.0" >&2; exit 1; }

python3 -I "$RECIPE_DIR/scripts/verify_fb_used.py" \
  --dataset-id "$DATASET_ID" \
  --data-root "$DATA_ROOT" \
  --source "$SRC" \
  --manifest "$RECIPE_DIR/manifest.toml" \
  --expect-columns 2344 \
  --step-seconds 15 \
  --min-segment 1000 \
  --idle-max-mib 16 \
  --max-mib 81920 \
  --min-samples 1000 \
  --min-distinct 10000

echo "[$(date -Is)] verify done dataset=$DATASET_ID"
