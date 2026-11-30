#!/usr/bin/env bash
# Independently re-decode the local .RData files and byte-compare every sample.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="rieth_tep_faultfree_process_variables_f64"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/verify.$RUN_TS.log" "$LOG_DIR/verify.latest.log") 2>&1
echo "[$(date -Is)] verify start dataset=$DATASET_ID"

for name in TEP_FaultFree_Training.RData:ec126484534331f85001d8c4ebce6d17 \
            TEP_FaultFree_Testing.RData:38ad9810fc871026157086ae2c2f0ee9; do
  printf '%s  %s\n' "${name#*:}" "$DATA_ROOT/downloads/$DATASET_ID/${name%%:*}" | md5sum --check --status \
    || { echo "FATAL: md5 mismatch for ${name%%:*}" >&2; exit 1; }
done
echo "source_md5=ok"

python3 "$RECIPE_DIR/scripts/tep.py" verify \
  --downloads "$DATA_ROOT/downloads/$DATASET_ID" \
  --samples-dir "$DATA_ROOT/samples/$DATASET_ID" \
  --index "$DATA_ROOT/index/$DATASET_ID/samples.jsonl" \
  --stats "$DATA_ROOT/filtered/$DATASET_ID/ingest_stats.json" \
  --data-root "$DATA_ROOT" \
  --manifest "$RECIPE_DIR/manifest.toml"

echo "[$(date -Is)] verify done dataset=$DATASET_ID"
