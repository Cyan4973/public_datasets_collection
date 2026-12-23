#!/usr/bin/env bash
# Build opm_fwd_employment_annualized_adjusted_basic_pay_usd_u32 from the pinned local downloads only
# (no network). Re-checks each pay column chunk against the SHA-256 recorded at download time, decodes
# the annualized_adjusted_basic_pay column of every pinned September snapshot (Thrift footer, ZSTD pages
# via the zstd CLI, PLAIN BYTE_ARRAY dictionary, RLE/bit-packed definition levels and indices), drops
# nulls and the literal REDACTED, parses the remaining canonical decimal strings and writes them as
# little-endian uint32 in published row order (one sample per snapshot) plus the sample index.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="opm_fwd_employment_annualized_adjusted_basic_pay_usd_u32"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID"

command -v zstd >/dev/null || { echo "ERROR: the zstd command-line tool is required"; exit 1; }
# Synthetic self-test of the pure-stdlib RLE / thrift / parquet decoding (+ zstd CLI).
python3 -I -B "$RECIPE_DIR/scripts/selftest_opmpq.py"

python3 -I -B "$RECIPE_DIR/scripts/opm_pay.py" build "$RECIPE_DIR/resources.tsv" \
  "$DATA_ROOT/downloads/$DATASET_ID" "$DATA_ROOT" "$DATASET_ID"

echo "[$(date -Is)] build done dataset=$DATASET_ID"
