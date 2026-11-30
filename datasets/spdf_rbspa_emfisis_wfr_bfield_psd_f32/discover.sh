#!/usr/bin/env bash
# Authoring-time helper (metadata only): list the HelioCloud RBSP-A EMFISIS WFR
# L2 spectral-matrix-diagonal year prefixes (S3 ListObjectsV2, one page per
# year, at most 366 keys each), fetch the first 64 KiB (CDF header + global
# attributes) of each file-name-eligible key (about 430 x 64 KiB = 27 MB), and
# regenerate sources.tsv with the deterministic day selection of
# scripts/discover.py (file name AND in-file Data_version must be 1.6.4). download.sh does NOT run
# this; it uses the committed sources.tsv. Usage: bash discover.sh [OUT]
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="spdf_rbspa_emfisis_wfr_bfield_psd_f32"
OUT="${1:-$RECIPE_DIR/sources.tsv}"
WORK="$DATA_ROOT/logs/$DATASET_ID/discover"
BUCKET="https://gov-nasa-hdrl-data1.s3.amazonaws.com/"
PREFIX="spdf/cdaweb/data/rbsp/rbspa/l2/emfisis/wfr/spectral-matrix-diagonal/"
COUNT=40
export PYTHONDONTWRITEBYTECODE=1

mkdir -p "$WORK"
rm -f "$WORK"/list_*.xml
for year in 2012 2013 2014 2015 2016 2017 2018 2019; do
  curl --fail --silent --show-error --max-time 120 --retry 5 -G \
    --data-urlencode "list-type=2" --data-urlencode "prefix=$PREFIX$year/" \
    -o "$WORK/list_$year.xml" "$BUCKET"
done
python3 -I "$RECIPE_DIR/scripts/discover.py" eligible --pages "$WORK"/list_*.xml --out "$WORK/eligible_keys.txt"
mkdir -p "$WORK/heads"
while read -r key; do
  head="$WORK/heads/$(basename "$key")"
  [ -f "$head" ] && [ "$(stat -c %s "$head")" = 65536 ] && continue
  curl --fail --silent --show-error --max-time 60 --retry 5 --range 0-65535 \
    -o "$head" "$BUCKET$key" < /dev/null
done < "$WORK/eligible_keys.txt"
python3 -I "$RECIPE_DIR/scripts/discover.py" select --pages "$WORK"/list_*.xml --heads "$WORK/heads" \
  --count "$COUNT" --out "$OUT"
sha256sum "$OUT"
