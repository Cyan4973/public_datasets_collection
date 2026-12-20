#!/usr/bin/env bash
# Build one little-endian uint16 sample per (series, UTC day) from the locally
# downloaded Azure LLM Inference Trace 2024 CSVs only: GeneratedTokens and
# ContextTokens, each kept separately for the code and conversation services.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="azure_llm2024_inference_generated_tokens_u16"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID data_root=$DATA_ROOT"

check_input() {  # name bytes sha256
  local path="$DOWNLOAD_DIR/$1"
  [[ -f "$path" ]] || { echo "FATAL: missing $path (run download.sh first)" >&2; exit 1; }
  [[ "$(stat -c %s "$path")" == "$2" ]] || { echo "FATAL: size mismatch for $path" >&2; exit 1; }
  printf '%s  %s\n' "$3" "$path" | sha256sum --check --status \
    || { echo "FATAL: sha256 mismatch for $path" >&2; exit 1; }
}
check_input AzureLLMInferenceTrace_code_1week.csv 691989454 71de5c55cbc35f8f1ed0b6b7806b4cd1e9764b0058469725a6aac98023a1448f
check_input AzureLLMInferenceTrace_conv_1week.csv 1135195393 a0cc9b969a9bbf0fd811802cbf4323edd3a209ace791e3799ad4f9207f213941
echo "inputs ok"

python3 -I "$RECIPE_DIR/scripts/build_service_days.py" \
  --dataset-id "$DATASET_ID" \
  --data-root "$DATA_ROOT"

echo "[$(date -Is)] build done dataset=$DATASET_ID"
