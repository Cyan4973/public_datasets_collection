#!/usr/bin/env bash
# Documentation of how sources.tsv was resolved (2026-12-24). Not run by
# download.sh. Lists the anonymous NODD bucket noaa-nos-coastal-lidar-pds
# (ListObjectsV2 with continuation tokens, prefixes laz/geoid18/8788/ and
# laz/geoid18/6311/), selects 72 tiles content-blind (36 from 8788, 18 each from 6311 Delivery_1 and _2)
# (scripts/resolve_sources.py select), pins each selected key's
# Content-Length and ETag with HEAD, fetches a 4 KiB header range and the
# chunk-table+EVLR tail range of each, and pins the per-tile facts
# (scripts/resolve_sources.py pin). About 2.5 MB of transfer.
# Writes to a scratch dir; compare with the committed sources.tsv before replacing.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
OUT="${1:-/tmp/autocollect/noaa_ocm_olc_leica_als60_lidar_agc_user_data_u8/discover}"
BUCKET="https://noaa-nos-coastal-lidar-pds.s3.amazonaws.com"
mkdir -p "$OUT/list" "$OUT/hdr" "$OUT/tail"
rm -f "$OUT"/list/*.xml

for p in 8788 6311; do
  next_marker=""
  page=0
  while :; do
    page=$((page + 1))
    url="$BUCKET/?list-type=2&prefix=laz/geoid18/$p/"
    if [[ -n "$next_marker" ]]; then
      url="$url&continuation-token=$(python3 -I -c 'import sys,urllib.parse; print(urllib.parse.quote(sys.argv[1], safe=""))' "$next_marker")"
    fi
    curl -fsS --max-time 120 -o "$OUT/list/$p.$page.xml" "$url"
    next_marker="$(grep -o '<NextContinuationToken>[^<]*' "$OUT/list/$p.$page.xml" | sed 's/<NextContinuationToken>//' || true)"
    if [[ -z "$next_marker" ]]; then
      grep -q '<IsTruncated>false</IsTruncated>' "$OUT/list/$p.$page.xml" || { echo "listing $p not terminated" >&2; exit 1; }
      break
    fi
  done
done

python3 -I "$RECIPE_DIR/scripts/resolve_sources.py" list "$OUT/tiles.tsv" "$OUT"/list/*.xml
python3 -I "$RECIPE_DIR/scripts/resolve_sources.py" select "$OUT/tiles.tsv" > "$OUT/selected.tsv"

: > "$OUT/heads.tsv"
tail -n +2 "$OUT/selected.tsv" | while IFS=$'\t' read -r _project _group sid key size _etag _lm; do
  hdrs="$(curl -fsSI --max-time 60 "$BUCKET/$key" | tr -d '\r')"
  len="$(awk -F': ' 'tolower($1)=="content-length"{print $2}' <<<"$hdrs" | tail -1)"
  etag="$(awk -F': ' 'tolower($1)=="etag"{print $2}' <<<"$hdrs" | tail -1 | tr -d '"')"
  printf '%s\t%s\t%s\n' "$sid" "$len" "$etag" >> "$OUT/heads.tsv"
  [[ -s "$OUT/hdr/$sid.head" ]] || curl -fsS --max-time 60 -r 0-4095 -o "$OUT/hdr/$sid.head" "$BUCKET/$key"
  # chunk table pointer = int64 at offset_to_point_data (u32 at header byte 96)
  tp="$(python3 -I -c 'import struct,sys; h=open(sys.argv[1],"rb").read(); o=struct.unpack_from("<I",h,96)[0]; print(struct.unpack_from("<q",h,o)[0])' "$OUT/hdr/$sid.head")"
  [[ -s "$OUT/tail/$sid.tail" ]] || curl -fsS --max-time 60 -r "$tp-$((size - 1))" -o "$OUT/tail/$sid.tail" "$BUCKET/$key"
done

python3 -I "$RECIPE_DIR/scripts/resolve_sources.py" pin "$OUT/selected.tsv" "$OUT/hdr" "$OUT/tail" \
  "$OUT/heads.tsv" "$REPO_ROOT/tools/laz" "$OUT/sources.tsv"
if [[ -f "$RECIPE_DIR/sources.tsv" ]]; then
  diff -q "$OUT/sources.tsv" "$RECIPE_DIR/sources.tsv" && echo "sources.tsv unchanged"
fi

# Field-identity probe of the leading >= 50,000 points of every pinned tile
# (about 30 MB). Any FAIL line must be added to resolve_sources.EXCLUDE (and
# excluded.tsv) and discovery re-run until no tile fails.
python3 -I "$RECIPE_DIR/scripts/probe_user_data.py" "$OUT/sources.tsv" "$OUT/tail" "$OUT/probe" \
  "$REPO_ROOT/tools/laz" 32
