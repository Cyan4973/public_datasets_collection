#!/usr/bin/env bash
# Authoring-time helper (metadata only): list the HelioCloud Wind/WAVES TNR L2
# year prefixes (S3 ListObjectsV2, one page per year, at most 366 keys each),
# fetch the first 64 KiB (CDF header, global attributes, Epoch zVDR) of the
# candidate keys nearest to 36 evenly spaced target dates (6 per target, about
# 200 x 64 KiB = 13 MB), and regenerate sources.tsv with the deterministic
# selection of scripts/discover.py. download.sh does NOT run this; it uses the
# committed sources.tsv. Usage: bash discover.sh [OUT]
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="spdf_wind_waves_tnr_l2_psd_f64"
OUT="${1:-$RECIPE_DIR/sources.tsv}"
WORK="$DATA_ROOT/logs/$DATASET_ID/discover"
BUCKET="https://gov-nasa-hdrl-data1.s3.amazonaws.com/"
PREFIX="spdf/cdaweb/data/wind/waves/tnr_l2/"
COUNT=36
PER_TARGET=6
export PYTHONDONTWRITEBYTECODE=1

mkdir -p "$WORK/heads"
rm -f "$WORK"/list_*.xml
for year in $(seq 1994 2026); do
  curl --fail --silent --show-error --max-time 120 --retry 5 -G \
    --data-urlencode "list-type=2" --data-urlencode "prefix=$PREFIX$year/" \
    -o "$WORK/list_$year.xml" "$BUCKET" < /dev/null
done
python3 -I "$RECIPE_DIR/scripts/discover.py" candidates --pages "$WORK"/list_*.xml \
  --count "$COUNT" --per-target "$PER_TARGET" --out "$WORK/candidate_keys.txt"
while read -r key; do
  head="$WORK/heads/$(basename "$key")"
  [ -f "$head" ] && [ "$(stat -c %s "$head")" = 65536 ] && continue
  curl --fail --silent --show-error --max-time 60 --retry 5 --range 0-65535 \
    -o "$head" "$BUCKET$key" < /dev/null
done < "$WORK/candidate_keys.txt"
python3 -I "$RECIPE_DIR/scripts/discover.py" select --pages "$WORK"/list_*.xml --heads "$WORK/heads" \
  --count "$COUNT" --per-target "$PER_TARGET" --out "$OUT"
sha256sum "$OUT"
