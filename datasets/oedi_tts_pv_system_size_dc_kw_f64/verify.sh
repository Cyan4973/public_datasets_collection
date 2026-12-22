#!/usr/bin/env bash
# Verify oedi_tts_pv_system_size_dc_kw_f64: re-decode every state's column
# chunk from the downloads, re-apply the > 0 filter on an independent code
# path (struct.iter_unpack), require byte equality with each sample, re-check
# the index (counts, drop counts, sha256, min/max from the stored doubles,
# distinct counts), footer statistics, non-degeneracy and plausibility, the
# exact state sample set, the manifest sample_count / total_size_bytes, the
# acceptance floors and the 1 GB primary cap.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="oedi_tts_pv_system_size_dc_kw_f64"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"

mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/verify.$RUN_TS.log" "$LOG_DIR/verify.latest.log") 2>&1
echo "[$(date -Is)] verify start dataset=$DATASET_ID"

python3 -I -B "$RECIPE_DIR/scripts/tts.py" verify "$RECIPE_DIR/resources.tsv" "$DATA_ROOT" "$DATASET_ID" "$RECIPE_DIR/manifest.toml"
echo "[$(date -Is)] verify done dataset=$DATASET_ID"
