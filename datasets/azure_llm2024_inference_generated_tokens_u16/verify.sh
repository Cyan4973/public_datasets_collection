#!/usr/bin/env bash
# Independently re-derive every (series, UTC day) sample from the local traces
# and check bytes, index, stats, manifest totals and the missing-value policy.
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
exec > >(tee "$LOG_DIR/verify.$RUN_TS.log" "$LOG_DIR/verify.latest.log") 2>&1
echo "[$(date -Is)] verify start dataset=$DATASET_ID data_root=$DATA_ROOT"

for spec in \
    "AzureLLMInferenceTrace_code_1week.csv 71de5c55cbc35f8f1ed0b6b7806b4cd1e9764b0058469725a6aac98023a1448f" \
    "AzureLLMInferenceTrace_conv_1week.csv a0cc9b969a9bbf0fd811802cbf4323edd3a209ace791e3799ad4f9207f213941"; do
  read -r name sha <<<"$spec"
  printf '%s  %s\n' "$sha" "$DOWNLOAD_DIR/$name" | sha256sum --check --quiet \
    || { echo "VERIFY FAILED: source checksum mismatch for $name" >&2; exit 1; }
done

python3 -I "$RECIPE_DIR/scripts/verify_service_days.py" \
  --dataset-id "$DATASET_ID" \
  --data-root "$DATA_ROOT" \
  --manifest "$RECIPE_DIR/manifest.toml"

echo "[$(date -Is)] verify done dataset=$DATASET_ID"
