#!/usr/bin/env bash
# Independently re-derive every sample from the local archive and check it.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="hf_comma_steering_control_audi_a3_lateral_dynamics_f64"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
ARCHIVE="$DATA_ROOT/downloads/$DATASET_ID/AUDI_A3_3RD_GEN.zip"
ZIP_SHA256="5404ed37fdb336817338788af27ec8b10aab1ef1a7213e34c014f261df43265f"

mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/verify.$RUN_TS.log" "$LOG_DIR/verify.latest.log") 2>&1
echo "[$(date -Is)] verify start dataset=$DATASET_ID"

if ! printf '%s  %s\n' "$ZIP_SHA256" "$ARCHIVE" | sha256sum --check --status; then
  echo "FATAL: archive missing or SHA-256 mismatch" >&2
  exit 1
fi

python3 -I "$RECIPE_DIR/scripts/verify_samples.py" \
  --archive "$ARCHIVE" \
  --samples-dir "$DATA_ROOT/samples/$DATASET_ID" \
  --index "$DATA_ROOT/index/$DATASET_ID/samples.jsonl" \
  --stats "$DATA_ROOT/filtered/$DATASET_ID/ingest_stats.json" \
  --data-root "$DATA_ROOT" \
  --manifest "$RECIPE_DIR/manifest.toml" \
  --expected-members 3500

echo "[$(date -Is)] verify done dataset=$DATASET_ID"
