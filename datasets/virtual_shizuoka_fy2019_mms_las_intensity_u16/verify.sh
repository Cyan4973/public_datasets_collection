#!/usr/bin/env bash
# Independent verification: re-inflate every pinned zip with raw zlib (own
# local-header parse, CRC-32 and length check), re-extract Intensity with
# struct.iter_unpack, byte-compare with the samples, and check the index, the
# manifest counts, regime/degeneracy guards, repository floors and the 1 GB cap.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) ROOT="$DATA_DIR" ;; *) ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="virtual_shizuoka_fy2019_mms_las_intensity_u16"
LOG_DIR="$ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/verify.$RUN_TS.log" "$LOG_DIR/verify.latest.log") 2>&1
echo "[$(date -Is)] verify start dataset=$DATASET_ID"

python3 -I "$RECIPE_DIR/scripts/vsz_intensity.py" verify \
  --sources "$RECIPE_DIR/sources.tsv" \
  --data-root "$ROOT" \
  --manifest "$RECIPE_DIR/manifest.toml" \
  --jobs "${JOBS:-0}"

echo "[$(date -Is)] verify done dataset=$DATASET_ID"
