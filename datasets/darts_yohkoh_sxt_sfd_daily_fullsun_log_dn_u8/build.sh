#!/usr/bin/env bash
# Local files only: decode the 520 pinned SXT daily GIFs written by download.sh,
# keep native 4.9"/px frames (drop 2x2-replicated 9.8" frames, dominant-value
# frames and duplicates) and write each kept frame's 512x512 colour-table
# indices (SXT log-compressed codes, palette NOT applied) as one raw uint8
# sample, plus filtered/<id>/selection.tsv and index/<id>/samples.jsonl.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="darts_yohkoh_sxt_sfd_daily_fullsun_log_dn_u8"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"

mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID"

# GIF/LZW decoder self-test on synthetic GIFs first (no files written).
(cd "$(mktemp -d)" && python3 -I -B "$RECIPE_DIR/scripts/selftest_sxt_gif.py")

[[ -s "$DATA_ROOT/downloads/$DATASET_ID/SHA256SUMS" ]] || {
  echo "missing SHA256SUMS: run download.sh first" >&2; exit 1; }

python3 -I -B "$RECIPE_DIR/scripts/sxt_sfd.py" build --repo-root "$REPO_ROOT" \
  --data-dir "$DATA_DIR" --sources "$RECIPE_DIR/sources.tsv"

echo "[$(date -Is)] build done dataset=$DATASET_ID"
