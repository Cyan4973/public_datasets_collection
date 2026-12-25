#!/usr/bin/env bash
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) ;; *) DATA_DIR="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="nea_jeff40_proton_stable_mf6_kalbach_emission_spectrum_f64"
LOG_DIR="$DATA_DIR/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/verify.$RUN_TS.log" "$LOG_DIR/verify.latest.log") 2>&1
echo "[$(date -Is)] verify start dataset=$DATASET_ID"

ZIP="$DATA_DIR/downloads/$DATASET_ID/JEFF40-Evaluations-Proton-Stable.zip"
[ "$(stat -c %s "$ZIP")" = "199066952" ] || { echo "FATAL: zip size mismatch" >&2; exit 1; }
printf '%s  %s\n' "4c71d97d1004f96175fede1db4a1cb46" "$ZIP" | md5sum --check --status \
  || { echo "FATAL: zip md5 mismatch" >&2; exit 1; }

python3 -B "$RECIPE_DIR/scripts/verify.py" \
  --zip "$ZIP" \
  --members "$RECIPE_DIR/scripts/expected_members.txt" \
  --samples-dir "$DATA_DIR/samples/$DATASET_ID" \
  --index "$DATA_DIR/index/$DATASET_ID/samples.jsonl" \
  --stats "$DATA_DIR/filtered/$DATASET_ID/ingest_stats.json" \
  --manifest "$RECIPE_DIR/manifest.toml" \
  --data-root "$DATA_DIR"

echo "[$(date -Is)] verify done dataset=$DATASET_ID"
