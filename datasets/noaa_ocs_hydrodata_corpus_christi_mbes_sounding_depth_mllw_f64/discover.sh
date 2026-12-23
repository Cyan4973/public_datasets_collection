#!/usr/bin/env bash
# Documentation of how surveys.tsv was resolved (NOT part of download/build/verify).
# Lists s3://noaa-ocs-hydrodata-pds/03-Staging/Qualified/ and Qualified/ anonymously
# (ListObjectsV2, paginated), fetches every Qualified/<id>/<id>.json STAC item, then
# runs scripts/discover.py to select the Port of Corpus Christi CC-BY-4.0
# <id>_MB_MLLW_1of1.parquet assets. The pinned surveys.tsv came from the listing of
# 2026-12-23 (2,696 keys under 03-Staging/Qualified/, 423 STAC items).
#
# Usage: bash discover.sh [OUT_DIR]   (default /tmp/autocollect/noaa_ocs_discover)
set -euo pipefail
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
OUT="${1:-/tmp/autocollect/noaa_ocs_discover}"
BASE="https://noaa-ocs-hydrodata-pds.s3.amazonaws.com"
mkdir -p "$OUT/pages" "$OUT/stac"

list_prefix() {  # prefix tag -> $OUT/<tag>.tsv (key, last_modified, etag, size)
  local prefix="$1" tag="$2" cont="" i=0
  : > "$OUT/$tag.tsv"
  while :; do
    local url="$BASE/?list-type=2&prefix=$prefix"
    [ -n "$cont" ] && url="$url&continuation-token=$(python3 -I -c 'import sys,urllib.parse;print(urllib.parse.quote(sys.argv[1],safe=""))' "$cont")"
    curl -fsS --retry 5 --max-time 120 -o "$OUT/pages/$tag.$i.xml" "$url"
    python3 -I - "$OUT/pages/$tag.$i.xml" >> "$OUT/$tag.tsv" <<'PY'
import re, sys
x = open(sys.argv[1], encoding="utf-8").read()
for m in re.finditer(r"<Contents><Key>(.*?)</Key><LastModified>(.*?)</LastModified><ETag>&quot;(.*?)&quot;</ETag>.*?<Size>(\d+)</Size>", x):
    print("\t".join(m.groups()))
PY
    # S3 pagination cursor (NextContinuationToken element), not a credential
    cont="$(python3 -I -c 'import re,sys;m=re.search(r"<NextContinuationToken>(.*?)</NextContinuationToken>",open(sys.argv[1]).read());print(m.group(1) if m else "")' "$OUT/pages/$tag.$i.xml")"
    [ -z "$cont" ] && break
    i=$((i + 1))
  done
  echo "$tag: $(wc -l < "$OUT/$tag.tsv") keys"
}

list_prefix "03-Staging/Qualified/" staging_qualified
list_prefix "Qualified/" qualified

awk -F'\t' '$1 ~ /^Qualified\/[^\/]+\/[^\/]+\.json$/ && $1 !~ /collection\.json$/ {print $1}' "$OUT/qualified.tsv" |
while read -r key; do
  f="$OUT/stac/$(basename "$key")"
  [ -s "$f" ] || curl -fsS --retry 5 --max-time 60 -o "$f" "$BASE/$key"
done

python3 -I "$RECIPE_DIR/scripts/discover.py" --listing "$OUT/staging_qualified.tsv" --stac-dir "$OUT/stac" \
  --listing-date "$(date -u +%Y-%m-%d)" --out "$OUT/surveys.tsv"
echo "compare: diff <(grep -v '^#' $OUT/surveys.tsv) <(grep -v '^#' $RECIPE_DIR/surveys.tsv)"
