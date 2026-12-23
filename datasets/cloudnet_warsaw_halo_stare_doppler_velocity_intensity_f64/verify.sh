#!/usr/bin/env bash
# Independently re-derive every sample: re-check each source file (size, md5),
# decode it with a second decoder (per-line regular expressions over the ASCII
# text; build uses byte splitting and positional fields), compare the re-packed
# float64 arrays byte-for-byte with the samples, re-check the velocity lattice
# (|k| <= 512 steps of 0.03822043 m/s, |v| <= 19.6) and the intensity range on
# the STORED values, recompute statistics and degeneracy rules (same rules as
# build: no missing values, constant samples, too few distinct values, mode
# share >= 0.80 for velocity / >= 0.50 for intensity, or duplicate samples are
# fatal), and check index rows and manifest totals.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in
  /*) DATA_ROOT="$DATA_DIR" ;;
  *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;;
esac
DATASET_ID="cloudnet_warsaw_halo_stare_doppler_velocity_intensity_f64"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/verify.$RUN_TS.log" "$LOG_DIR/verify.latest.log") 2>&1
echo "[$(date -Is)] verify start dataset=$DATASET_ID data_root=$DATA_ROOT"

export PYTHONDONTWRITEBYTECODE=1
python3 -I "$RECIPE_DIR/scripts/halo.py" verify \
  --sources "$RECIPE_DIR/sources.tsv" \
  --downloads "$DATA_ROOT/downloads/$DATASET_ID" \
  --data-root "$DATA_ROOT" \
  --manifest "$RECIPE_DIR/manifest.toml"

echo "[$(date -Is)] verify done dataset=$DATASET_ID"
