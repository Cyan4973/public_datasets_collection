#!/usr/bin/env bash
# Documentation of how sources.tsv was resolved. Not part of the download/build
# contract: download.sh only reads the pinned sources.tsv.
#
# scripts/select_days.py computes 72 evenly spaced target dates over
# 2008-08-01 .. 2026-11-30, lists each date's
#   fermi/data/gbm/daily/YYYY/MM/DD/current/glg_cspec_n0_
# prefix through the anonymous nasa-heasarc S3 ListObjectsV2 API (curl),
# takes the highest version key, range-fetches its first 64 KiB, validates the
# FITS headers and enforces the row floor (snapping to nearby days if needed).
#
# Usage: bash discover.sh [WORK_DIR]   (default /tmp/autocollect/<id>/discover)
set -euo pipefail

DATASET_ID="fermi_gbm_daily_cspec_nai_channel_counts_u16"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
WORK_DIR="${1:-/tmp/autocollect/$DATASET_ID/discover}"
mkdir -p "$WORK_DIR"

python3 "$RECIPE_DIR/scripts/select_days.py" --work-dir "$WORK_DIR" --out "$WORK_DIR/sources.selected.tsv"
echo "selected inventory: $WORK_DIR/sources.selected.tsv (copy to $RECIPE_DIR/sources.tsv)"
