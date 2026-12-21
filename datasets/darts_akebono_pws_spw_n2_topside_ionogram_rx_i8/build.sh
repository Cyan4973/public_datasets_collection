#!/usr/bin/env bash
# Local files only: decode the pinned n2 sounding CDFs written by download.sh
# and emit one raw int8 RX sample (256 frequency steps x 128 echo delays) per
# kept sounding, plus filtered/<id>/selection.tsv and index/<id>/samples.jsonl.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="darts_akebono_pws_spw_n2_topside_ionogram_rx_i8"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"

mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID"

# Parser, refusal and keep-rule self-test on synthetic CDF v3 files first.
(cd "$(mktemp -d)" && python3 -I -B "$RECIPE_DIR/scripts/selftest_akebono_cdf.py")

[[ -s "$DATA_ROOT/downloads/$DATASET_ID/validation.tsv" ]] || {
  echo "missing validation.tsv: run download.sh first" >&2; exit 1; }

python3 -I -B "$RECIPE_DIR/scripts/akebono_n2.py" build --repo-root "$REPO_ROOT" \
  --data-dir "$DATA_DIR" --sources "$RECIPE_DIR/sources.tsv"

echo "[$(date -Is)] build done dataset=$DATASET_ID"
