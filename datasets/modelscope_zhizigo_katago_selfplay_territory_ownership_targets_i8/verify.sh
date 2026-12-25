#!/usr/bin/env bash
# Independently re-derive every sample from the downloaded npz files (hand-rolled
# zip central-directory walk + raw zlib inflate + regex npy header + per-point
# C-order gather) and byte-compare against the emitted samples and index.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="modelscope_zhizigo_katago_selfplay_territory_ownership_targets_i8"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
SAMPLES_DIR="$DATA_ROOT/samples/$DATASET_ID"
INDEX="$DATA_ROOT/index/$DATASET_ID/samples.jsonl"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/verify.$RUN_TS.log" "$LOG_DIR/verify.latest.log") 2>&1
echo "[$(date -Is)] verify start dataset=$DATASET_ID"

[ -s "$INDEX" ] || { echo "FATAL: missing $INDEX (run build.sh)" >&2; exit 1; }
grep -q "^MIT License" "$DOWNLOAD_DIR/LICENSE" || { echo "FATAL: LICENSE missing or not MIT" >&2; exit 1; }
echo "ee9de7336154898c329dde41fedc8b2fd88b59e89428974eab04994f5ccb53f1  $DOWNLOAD_DIR/selfplay_zhizi.cfg" \
  | sha256sum --check --status || { echo "FATAL: selfplay_zhizi.cfg missing or sha256 mismatch" >&2; exit 1; }
grep -q "^bSizes = 7,9,11,13,15,17,19,  8,10,12,14,16,18" "$DOWNLOAD_DIR/selfplay_zhizi.cfg" \
  || { echo "FATAL: selfplay_zhizi.cfg lacks the pinned bSizes line" >&2; exit 1; }

python3 -I "$RECIPE_DIR/scripts/verify_vt.py" \
  --manifest "$RECIPE_DIR/manifest.toml" \
  --members "$RECIPE_DIR/scripts/members.tsv" \
  --download-dir "$DOWNLOAD_DIR" \
  --data-root "$DATA_ROOT" \
  --index "$INDEX"

n_files="$(find "$SAMPLES_DIR" -type f | wc -l | tr -d ' ')"
n_index="$(grep -c . "$INDEX")"
[ "$n_files" = "$n_index" ] || { echo "FATAL: sample tree has $n_files files, index has $n_index" >&2; exit 1; }

echo "[$(date -Is)] verify done dataset=$DATASET_ID"
