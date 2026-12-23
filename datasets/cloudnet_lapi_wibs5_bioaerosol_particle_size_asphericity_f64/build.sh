#!/usr/bin/env bash
# Build per-particle float64 samples from the local pinned WIBS-5 HDF5 files.
# For every file of sources.tsv with >= 1,000 particles, emit two raw
# little-endian float64 samples, the logical bytes of /NEO/ParticleData/Size_um
# and /NEO/ParticleData/Asphericity in stored particle order (no value
# conversion), plus index/<id>/samples.jsonl and index/<id>/ingest_stats.json.
# Local files only.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in
  /*) DATA_ROOT="$DATA_DIR" ;;
  *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;;
esac
DATASET_ID="cloudnet_lapi_wibs5_bioaerosol_particle_size_asphericity_f64"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
PY="$RECIPE_DIR/scripts/wibs.py"

mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID data_root=$DATA_ROOT"

python3 -I "$PY" selftest
python3 -I "$PY" check-sources --sources "$RECIPE_DIR/sources.tsv"
rm -rf "$DATA_ROOT/samples/$DATASET_ID" "$DATA_ROOT/index/$DATASET_ID"
python3 -I "$PY" build --sources "$RECIPE_DIR/sources.tsv" --data-root "$DATA_ROOT"
echo "[$(date -Is)] build done dataset=$DATASET_ID"
