#!/usr/bin/env bash
# Local files only: for each of the 31 pinned SELENE LRS SS-high v2.0 products
# downloaded by download.sh, re-check label and checksums, skip the 41-record
# per-pulse HEADER table, slice the IMAGE object (LINES range lines x 12000
# pulses, uint8, stored order) and write it unchanged as one raw sample; drop
# products where one DN covers >= 80% of the image or < 32 DN values occur.
# Writes filtered/<id>/selection.tsv and index/<id>/samples.jsonl.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="darts_selene_lrs_sndr_ss_high_radargram_echo_dn_u8"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"

mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID"

# Parser / slicer self-test on synthetic products first (scratch dir only).
(cd "$(mktemp -d)" && python3 -I -B "$RECIPE_DIR/scripts/selftest_lrs.py")

[[ -s "$DATA_ROOT/downloads/$DATASET_ID/SHA256SUMS" ]] || {
  echo "missing SHA256SUMS: run download.sh first" >&2; exit 1; }

python3 -I -B "$RECIPE_DIR/scripts/lrs_ss.py" --repo-root "$REPO_ROOT" \
  --data-dir "$DATA_DIR" --sources "$RECIPE_DIR/sources.tsv" build

echo "[$(date -Is)] build done dataset=$DATASET_ID"
