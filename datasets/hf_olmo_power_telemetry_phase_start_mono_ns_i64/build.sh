#!/usr/bin/env bash
# Decode start_mono_ns from the 40 downloaded phases.parquet files (local files
# only) and write one little-endian int64 sample per (run, node, rank) phase
# timeline plus the sample index.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATASET_ID="hf_olmo_power_telemetry_phase_start_mono_ns_i64"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in
  /*) DATA_ROOT="$DATA_DIR" ;;
  *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;;
esac
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID"

python3 -I -B "$RECIPE_DIR/scripts/selftest_olmopq.py"

# Re-check the pinned checksums of the local inputs before decoding.
while IFS=$'\t' read -r run decision size sha rest; do
  [[ "$run" == "run" || "$decision" != "keep" ]] && continue
  f="$DATA_ROOT/downloads/$DATASET_ID/runs/$run/phases.parquet"
  [[ -f "$f" ]] || { echo "FATAL: missing $f (run download.sh first)" >&2; exit 1; }
  printf '%s  %s\n' "$sha" "$f" | sha256sum --check --status || { echo "FATAL: sha256 mismatch for $f" >&2; exit 1; }
done < "$RECIPE_DIR/pins.tsv"
echo "inputs_ok"

python3 -I -B "$RECIPE_DIR/scripts/olmo_phases.py" build --data-root "$DATA_ROOT" --pins "$RECIPE_DIR/pins.tsv"
echo "[$(date -Is)] build done dataset=$DATASET_ID"
