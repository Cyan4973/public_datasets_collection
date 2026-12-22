#!/usr/bin/env bash
# Build one little-endian uint16 sample of declared residential built floor
# areas (surface_reelle_bati, m²) per local geo-DVF département x year file
# (delivery 2025-12, years 2021-2025).  Local files only.
#
# Missing-value policy (identical in verify.sh): only rows with type_local
# Appartement/Maison are used; an empty surface is dropped as missing (fatal
# above 1% of a year's residential rows); a non-integer string, a zero, a
# value > 65535, a malformed row, a foreign code_departement or a date outside
# the file's year is fatal.  Rows keep native file order (repeats of a local
# across parcels/dispositions are kept).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in
  /*) DATA_ROOT="$DATA_DIR" ;;
  *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;;
esac
DATASET_ID="etalab_geodvf_residential_built_surface_m2_u16"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID data_root=$DATA_ROOT"
python3 -I "$RECIPE_DIR/scripts/geodvf.py" build --data-root "$DATA_ROOT" --recipe-dir "$RECIPE_DIR"
echo "[$(date -Is)] build done dataset=$DATASET_ID"
