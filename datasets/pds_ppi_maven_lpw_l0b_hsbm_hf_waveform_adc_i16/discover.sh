#!/usr/bin/env bash
# Authoring-time helper (metadata only): fetch the PDS PPI Apache listings of
# maven-lpw-raw/data/hsbmhf/2015/01..11, select DAYS_PER_MONTH evenly spaced
# day files per month (v02, highest rNN, 2015-01-15..2015-11-30; see
# scripts/discover.py), fetch their per-file PDS4 labels, and regenerate
# sources.tsv with the label-declared CDF size + MD5 and burst count.
# download.sh does NOT run this; it uses the committed, SHA-256-pinned sources.tsv.
# Usage: bash discover.sh [OUT]
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="pds_ppi_maven_lpw_l0b_hsbm_hf_waveform_adc_i16"
OUT="${1:-$RECIPE_DIR/sources.tsv}"
WORK="$DATA_ROOT/logs/$DATASET_ID/discover"
BASE="https://pds-ppi.igpp.ucla.edu/data/maven-lpw-raw/data/hsbmhf"
export PYTHONDONTWRITEBYTECODE=1

mkdir -p "$WORK/listings" "$WORK/labels"
rm -f "$WORK"/listings/*.html "$WORK"/labels/*.xml
for m in 01 02 03 04 05 06 07 08 09 10 11; do
  curl --fail --silent --show-error --max-time 120 --retry 5 --retry-delay 5 --retry-all-errors \
    -o "$WORK/listings/2015_$m.html" "$BASE/2015/$m/" < /dev/null
done
python3 -I "$RECIPE_DIR/scripts/discover.py" select "$WORK"/listings/*.html > "$WORK/selected.txt"
while read -r stem; do
  curl --fail --silent --show-error --max-time 120 --retry 5 --retry-delay 5 --retry-all-errors \
    -o "$WORK/labels/$(basename "$stem").xml" "$BASE/$stem.xml" < /dev/null
done < "$WORK/selected.txt"
python3 -I "$RECIPE_DIR/scripts/discover.py" pin --out "$OUT" "$WORK"/labels/*.xml
sha256sum "$OUT"
