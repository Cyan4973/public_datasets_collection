#!/usr/bin/env bash
# Verify opm_fwd_employment_annualized_adjusted_basic_pay_usd_u32 from the pinned local downloads only
# (no network). Re-decodes every pinned snapshot, re-applies the missing-value policy with an independent
# token check (str.isdigit, no leading zeros, <= 2^32-1; REDACTED and nulls dropped; anything else fatal),
# compares every stored value, the index fields (incl. stored min/max, dropped counts, SHA-256), the
# manifest sample_count / total_size_bytes and the acceptance floors, and rejects constant or degenerate
# samples (n < 100000, < 1000 distinct values, mode share > 20%, implausible upper-byte usage).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="opm_fwd_employment_annualized_adjusted_basic_pay_usd_u32"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/verify.$RUN_TS.log" "$LOG_DIR/verify.latest.log") 2>&1
echo "[$(date -Is)] verify start dataset=$DATASET_ID"

command -v zstd >/dev/null || { echo "ERROR: the zstd command-line tool is required"; exit 1; }
# Synthetic self-test of the pure-stdlib RLE / thrift / parquet decoding (+ zstd CLI).
python3 -I -B "$RECIPE_DIR/scripts/selftest_opmpq.py"

python3 -I -B "$RECIPE_DIR/scripts/opm_pay.py" verify "$RECIPE_DIR/resources.tsv" \
  "$DATA_ROOT/downloads/$DATASET_ID" "$DATA_ROOT" "$DATASET_ID" "$RECIPE_DIR/manifest.toml"

echo "[$(date -Is)] verify done dataset=$DATASET_ID"
