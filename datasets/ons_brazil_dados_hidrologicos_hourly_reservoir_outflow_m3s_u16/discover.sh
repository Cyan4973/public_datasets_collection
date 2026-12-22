#!/usr/bin/env bash
# Re-resolve the pinned resource list (sources.tsv) from the live ONS CKAN
# package and the public S3 listing. Not part of the download/build/verify
# path; run it only to re-pin after an upstream revision or a scope change.
# Writes to a scratch directory and prints the diff against sources.tsv.
set -euo pipefail
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
WORK="${DISCOVER_WORK:-/tmp/ons_dados_hidrologicos_discover}"
mkdir -p "$WORK"
curl -fsS --max-time 120 --retry 5 -o "$WORK/package_show.json" \
  "https://dados.ons.org.br/api/3/action/package_show?id=dados_hidrologicos_ho"
curl -fsS --max-time 120 --retry 5 -o "$WORK/listing.xml" \
  "https://ons-aws-prod-opendata.s3.amazonaws.com/?list-type=2&prefix=dataset/dados_hidrologicos_ho/"
python3 -I -B "$RECIPE_DIR/scripts/discover.py" --ckan "$WORK/package_show.json" \
  --listing "$WORK/listing.xml" --out "$WORK/sources.tsv"
diff "$RECIPE_DIR/sources.tsv" "$WORK/sources.tsv" && echo "sources.tsv unchanged" || echo "sources.tsv differs (see above); copy $WORK/sources.tsv to re-pin"
