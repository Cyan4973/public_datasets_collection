#!/usr/bin/env bash
# Authoring-time helper (metadata and small sample ranges only): list the
# THEMIS SSL tha/l1/sst year directories, screen candidate days and regenerate
# sources.tsv with the deterministic day selection documented in
# scripts/discover.py. download.sh does NOT run this; it uses the committed
# sources.tsv. Usage: bash discover.sh [OUT]
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATASET_ID="themis_ssl_sst_l1_electron_fdf_compressed_counts_u8"
OUT="${1:-$RECIPE_DIR/sources.tsv}"
WORK="${DISCOVER_WORK:-${TMPDIR:-/tmp}/${DATASET_ID}_discover}"
export PYTHONDONTWRITEBYTECODE=1
mkdir -p "$WORK"
python3 -I "$RECIPE_DIR/scripts/discover.py" --work "$WORK" --out "$OUT"
sha256sum "$OUT"
