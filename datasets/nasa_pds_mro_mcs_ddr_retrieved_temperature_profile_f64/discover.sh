#!/usr/bin/env bash
# Metadata-only resolution of sources.tsv (INDEX.TAB + DDR.LBL + header range
# GETs, a few KB per volume). Not part of the acceptance path; documents how
# the pinned product list was produced. Writes sources.discovered.tsv.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="nasa_pds_mro_mcs_ddr_retrieved_temperature_profile_f64"
WORK="${DISCOVERY_DIR:-$DATA_ROOT/discovery/$DATASET_ID}"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"

mkdir -p "$WORK" "$LOG_DIR"
exec > >(tee "$LOG_DIR/discover.latest.log") 2>&1
python3 -I "$RECIPE_DIR/scripts/discover.py" --work "$WORK" \
  --out "$RECIPE_DIR/sources.discovered.tsv" --workers "${JOBS:-8}"
