#!/usr/bin/env bash
# Decode the downloaded DistillKit ranges (local files only) into one raw
# little-endian bfloat16 sample per Parquet row plus the sample index.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$REPO_ROOT"
DATA_DIR="${DATA_DIR:-.data}"
DATASET_ID="hf_glm47_distillkit_top128_logprobs_bf16"
LOG_DIR="$DATA_DIR/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID"

python3 -I "$RECIPE_DIR/scripts/selftest_glmpq.py"
python3 -I "$RECIPE_DIR/scripts/build_samples.py" "$RECIPE_DIR" "$DATA_DIR"

echo "[$(date -Is)] build done dataset=$DATASET_ID"
