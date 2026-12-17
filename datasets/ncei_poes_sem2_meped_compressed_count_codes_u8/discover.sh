#!/usr/bin/env bash
# Authoring-time helper (metadata only: directory listings and HEAD requests).
# Lists the NCEI POES/MetOp SEM L0b year and satellite directories for
# 1998-2014 and regenerates sources.tsv with the deterministic selection
# (one satellite-day per SEM-2 satellite per calendar quarter, see
# scripts/discover.py). download.sh does NOT run this; it uses the committed
# sources.tsv. Usage: bash discover.sh [OUT]
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="ncei_poes_sem2_meped_compressed_count_codes_u8"
OUT="${1:-$RECIPE_DIR/sources.tsv}"
WORK="$DATA_ROOT/logs/$DATASET_ID/discover"
BASE="https://www.ncei.noaa.gov/data/poes-metop-space-environment-monitor/access/l0b/v01r00"
export PYTHONDONTWRITEBYTECODE=1

mkdir -p "$WORK"
rm -f "$WORK"/list_*.html "$WORK"/year_*.html
get() { curl --fail --silent --show-error --location --max-time 120 --retry 5 --retry-delay 3 -o "$2" "$1" < /dev/null; }
for y in $(seq 1998 2014); do
  get "$BASE/$y/" "$WORK/year_$y.html"
  for sat in $(python3 -I "$RECIPE_DIR/scripts/discover.py" satdirs "$WORK/year_$y.html"); do
    get "$BASE/$y/$sat/" "$WORK/list_${y}_$sat.html"
  done
done
python3 -I "$RECIPE_DIR/scripts/discover.py" select --work "$WORK" --out "$OUT"
sha256sum "$OUT"
