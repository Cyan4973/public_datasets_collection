#!/usr/bin/env bash
# Authoring-time helper (HEAD requests and CDF descriptor ranges only, no
# moment values): resolve the fixed target rule (2008-01-01 + 50*k days,
# probes tha/thd/the rotating) to existing L1 mom files and regenerate
# sources.tsv as documented in scripts/discover.py. download.sh does NOT run
# this; it uses the committed sources.tsv. Usage: bash discover.sh [OUT]
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATASET_ID="themis_ssl_mom_l1_esa_ion_pressure_xx_word_i32"
OUT="${1:-$RECIPE_DIR/sources.tsv}"
WORK="${DISCOVER_WORK:-${TMPDIR:-/tmp}/${DATASET_ID}_discover}"
export PYTHONDONTWRITEBYTECODE=1
mkdir -p "$WORK"
python3 -I "$RECIPE_DIR/scripts/discover.py" --work "$WORK" --out "$OUT"
sha256sum "$OUT"
