#!/usr/bin/env bash
# Authoring-time helper (metadata only): list the HelioCloud MSL RAD obs-l2
# prefix with S3 ListObjectsV2 + continuation tokens (13 pages, ~12,300 keys)
# and regenerate sources.tsv with the deterministic selection of
# scripts/discover.py (latest vNN per day, 2015-274..2025-365, every 3rd day).
# download.sh does NOT run this; it uses the committed sources.tsv.
# Usage: bash discover.sh [OUT]
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="cdaweb_msl_rad_l2_let_neutral_histogram_f64"
OUT="${1:-$RECIPE_DIR/sources.tsv}"
WORK="$DATA_ROOT/logs/$DATASET_ID/discover"
BUCKET="https://gov-nasa-hdrl-data1.s3.amazonaws.com/"
PREFIX="spdf/cdaweb/data/aaa_planetary/msl/rad/cdf/obs-l2/"
export PYTHONDONTWRITEBYTECODE=1

mkdir -p "$WORK"
rm -f "$WORK"/list_*.xml
page=0
cursor=""
while :; do
  page=$((page + 1))
  args=(--data-urlencode "list-type=2" --data-urlencode "prefix=$PREFIX")
  [ -n "$cursor" ] && args+=(--data-urlencode "continuation-token=$cursor")
  out="$WORK/list_$(printf %03d "$page").xml"
  curl --fail --silent --show-error --max-time 120 --retry 5 -G "${args[@]}" -o "$out" "$BUCKET" < /dev/null
  cursor="$(grep -o '<NextContinuationToken>[^<]*' "$out" | sed 's/<NextContinuationToken>//' || true)"
  [ -z "$cursor" ] && break
  [ "$page" -lt 100 ] || { echo "too many listing pages" >&2; exit 1; }
done
python3 -I "$RECIPE_DIR/scripts/discover.py" --pages "$WORK"/list_*.xml --out "$OUT"
sha256sum "$OUT"
