#!/usr/bin/env bash
# Documents how sources.tsv was resolved (2026-12-19/20). Not part of the
# acceptance path: download.sh uses the committed sources.tsv. Re-running this
# produces a fresh snapshot that may differ as MagIC grows.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
DATASET_ID="magic_paleomag_measurement_magn_moment_f32"
OUT="$REPO_ROOT/$DATA_DIR/discovery/$DATASET_ID"
UA="openzl-public-datasets-magic-discover/1.0"
mkdir -p "$OUT/datacite"

curl --fail --silent --show-error --location --retry 5 --retry-all-errors --max-time 300 \
  --user-agent "$UA" --output "$OUT/contribution_search.json" \
  'https://api.earthref.org/v1/MagIC/search/contribution?n_max_rows=10000'

url='https://api.datacite.org/dois?query=doi%3A10.7288%2FV4%2FMAGIC%2F%2A&page%5Bsize%5D=1000&page%5Bcursor%5D=1&fields%5Bdois%5D=doi%2CrightsList%2Cversion%2Curl'
page=0
while [ -n "$url" ]; do
  page=$((page + 1))
  curl --fail --silent --show-error --location --retry 5 --retry-all-errors --max-time 300 \
    --user-agent "$UA" --output "$OUT/datacite/page_$(printf %03d "$page").json" "$url"
  url="$(python3 -I -c 'import json,sys; d=json.load(open(sys.argv[1])); print(d["links"].get("next","") if d.get("data") else "")' \
    "$OUT/datacite/page_$(printf %03d "$page").json")"
  [ "$page" -lt 50 ] || { echo "too many DataCite pages" >&2; exit 1; }
done

python3 -I "$RECIPE_DIR/scripts/discover.py" --search "$OUT/contribution_search.json" \
  --datacite-glob "$OUT/datacite/page_*.json" --out "$OUT/sources.tsv"
echo "wrote $OUT/sources.tsv (compare with $RECIPE_DIR/sources.tsv)"
