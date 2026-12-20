#!/usr/bin/env bash
# Documentation of how sources.tsv was resolved. Not part of the download/build
# contract: download.sh only reads the pinned sources.tsv.
#
# scripts/select_triggers.py lists every Fermi GBM trigger directory
# (2008-07-14 .. 2026-11-30) and every trigger's current/glg_cspec_n0_ prefix
# through the anonymous nasa-heasarc S3 ListObjectsV2 API (curl), keeps the
# triggers holding a CSPEC n0 .rsp2 (highest vNN), takes 300 evenly spaced
# members of that population, range-fetches the first 64 KiB of each and
# validates the PRIMARY / EBOUNDS / first SPECRESP MATRIX headers.
#
# Usage: bash discover.sh [WORK_DIR]   (default /tmp/autocollect/<id>/discover)
set -euo pipefail

DATASET_ID="heasarc_fermi_gbm_trigger_nai_rsp2_response_matrix_f32"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
WORK_DIR="${1:-/tmp/autocollect/$DATASET_ID/discover}"
mkdir -p "$WORK_DIR"

python3 -I -B "$RECIPE_DIR/scripts/select_triggers.py" --work-dir "$WORK_DIR" \
  --out "$WORK_DIR/sources.selected.tsv" --skips "$WORK_DIR/skips.tsv" \
  --population "$WORK_DIR/population.tsv"
echo "selected inventory: $WORK_DIR/sources.selected.tsv (copy to $RECIPE_DIR/sources.tsv)"
