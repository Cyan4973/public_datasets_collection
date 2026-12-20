#!/usr/bin/env bash
# Authoring-time helper (metadata only): page through the anonymous S3
# ListObjectsV2 listing of the SOFIE prefix on NASA's HelioCloud bucket
# (continuation tokens, about 6 pages of <= 1,000 keys) and regenerate
# sources.tsv with the deterministic selection of scripts/discover.py.
# download.sh does NOT run this; it uses the committed sources.tsv and its
# pinned SHA-256. Usage: bash discover.sh [OUT]
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="nasa_aim_sofie_l2_mesospheric_temperature_ice_extinction_f64"
OUT="${1:-$RECIPE_DIR/sources.tsv}"
WORK="$DATA_ROOT/logs/$DATASET_ID/discover"
BUCKET="https://gov-nasa-hdrl-data1.s3.amazonaws.com/"
PREFIX="spdf/cdaweb/data/aim/sofie/data/Level2/data_files/"
COUNT=340
MIN_SIZE=1000000
export PYTHONDONTWRITEBYTECODE=1

mkdir -p "$WORK"
rm -f "$WORK"/list_*.xml
next_page=""
i=0
while :; do
  i=$((i + 1))
  args=(-G --data-urlencode "list-type=2" --data-urlencode "prefix=$PREFIX")
  [ -n "$next_page" ] && args+=(--data-urlencode "continuation-token=$next_page")
  curl --fail --silent --show-error --max-time 120 --retry 5 "${args[@]}" \
    -o "$WORK/list_$(printf %03d "$i").xml" "$BUCKET" < /dev/null
  next_page="$(grep -o '<NextContinuationToken>[^<]*' "$WORK/list_$(printf %03d "$i").xml" | sed 's/<NextContinuationToken>//' || true)"
  [ -z "$next_page" ] && break
  [ "$i" -lt 100 ] || { echo "too many listing pages" >&2; exit 1; }
done
python3 -I "$RECIPE_DIR/scripts/discover.py" --pages "$WORK"/list_*.xml \
  --count "$COUNT" --min-size "$MIN_SIZE" --out "$OUT"
sha256sum "$OUT"
