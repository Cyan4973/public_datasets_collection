#!/usr/bin/env bash
# Documents how sources.tsv was resolved (metadata only: S3 listings plus 64 KiB
# gzip-prefix range reads of candidate -nd-int.fits.gz objects; no full downloads).
#
#   1. Page the anonymous ListObjectsV2 listing of galex/GR6/pipe/01-vsn/ (delimiter /).
#   2. Keep tile directories whose survey name starts with MIS (MISDR1/2/3, MISWZN/S,
#      MISGCS*, MIS2DFSGP, ...), sorted by directory name: 3,479 on 2026-12-21.
#      AIS lives in 02-vsn and is never considered; GI/NGA/DIS-type tiles are skipped.
#   3. For k = 0..15 start at position floor((2k+1) * N / 32) and advance until a tile
#      qualifies: exactly one d/00-visits/0001-img/*/<tile>_0001-nd-int.fits.gz key; the
#      header (decoded from a 64 KiB gzip prefix) passes galex_fits.check_regime
#      (BITPIX -32, 3840 x 3840, BSCALE 1, BZERO 0, BAND 1 = NUV, direct image,
#      MPSTYPE MIS, VISIT 1, 1300 s <= EXPTIME <= 1800 s, GRELEASE ops-v7*); and the
#      field centre is >= 1.5 deg from every earlier pick.
#   4. Write sources.tsv (key, ETag, size, Last-Modified, header SHA-256, pointing...).
# Re-running reproduces sources.tsv as long as the GR6 tree is unchanged.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SCRATCH="${DISCOVER_SCRATCH:-$(mktemp -d /tmp/galex_gr6_discover.XXXXXX)}"
PICKS=16
BUCKET="https://stpubdata.s3.amazonaws.com/"
VSN="galex/GR6/pipe/01-vsn/"
UA="openzl-public-datasets-galex-gr6/1.0"
OUT="$RECIPE_DIR/sources.tsv"
export PYTHONDONTWRITEBYTECODE=1
mkdir -p "$SCRATCH"
echo "scratch=$SCRATCH"

list_page() { # prefix delimiter token -> XML on stdout
  local args=(-G "$BUCKET" --data-urlencode "list-type=2" --data-urlencode "prefix=$1")
  [[ -n "$2" ]] && args+=(--data-urlencode "delimiter=$2")
  [[ -n "$3" ]] && args+=(--data-urlencode "continuation-token=$3")
  curl --fail --silent --show-error --retry 5 --retry-delay 3 --max-time 120 \
    --user-agent "$UA" "${args[@]}"
}

: > "$SCRATCH/tiles.txt"
tok=""
while :; do
  xml="$(list_page "$VSN" / "$tok")"
  grep -o '<CommonPrefixes><Prefix>[^<]*' <<<"$xml" | sed 's/.*<Prefix>//' >> "$SCRATCH/tiles.txt" || true
  if grep -q '<IsTruncated>true' <<<"$xml"; then
    tok="$(grep -o '<NextContinuationToken>[^<]*' <<<"$xml" | sed 's/.*>//')"
  else
    break
  fi
done
grep -E '^galex/GR6/pipe/01-vsn/[0-9]+-MIS' "$SCRATCH/tiles.txt" | LC_ALL=C sort > "$SCRATCH/mis.txt"
N="$(wc -l < "$SCRATCH/mis.txt")"
echo "vsn_dirs=$(wc -l < "$SCRATCH/tiles.txt") mis_tiles=$N"

printf '%s\n' "name	key	url	etag	object_size	last_modified	tile	visit	exptime	grelease	obs_date	ra_cent	dec_cent	glon	glat	header_bytes	header_sha256" > "$OUT.part"
for k in $(seq 0 $((PICKS - 1))); do
  pos=$(( (2 * k + 1) * N / (2 * PICKS) + 1 ))
  stop=$(( (2 * k + 3) * N / (2 * PICKS) + 1 ))
  ok=0
  while (( pos < stop && pos <= N )); do
    dir="$(sed -n "${pos}p" "$SCRATCH/mis.txt")"
    pos=$((pos + 1))
    tile="${dir%/}"; tile="${tile##*/}"; tile="${tile#*-}"
    xml="$(list_page "${dir}d/00-visits/0001-img/" "" "")"
    mapfile -t hits < <(grep -o '<Key>[^<]*/'"${tile}"'_0001-nd-int\.fits\.gz</Key><LastModified>[^<]*</LastModified><ETag>[^<]*</ETag><Size>[0-9]*' <<<"$xml" || true)
    if (( ${#hits[@]} != 1 )); then
      echo "skip tile=$tile nd_int_keys=${#hits[@]}"
      continue
    fi
    h="${hits[0]}"
    key="$(sed 's#<Key>\([^<]*\)</Key>.*#\1#' <<<"$h")"
    lm="$(sed 's#.*<LastModified>\([^<]*\)</LastModified>.*#\1#' <<<"$h")"
    etag="$(sed 's#.*<ETag>\([^<]*\)</ETag>.*#\1#; s#&quot;##g' <<<"$h")"
    size="$(sed 's#.*<Size>##' <<<"$h")"
    curl --fail --silent --show-error --retry 5 --retry-delay 3 --max-time 120 \
      --user-agent "$UA" --range 0-65535 --output "$SCRATCH/head.gz" "$BUCKET$key"
    if ! row="$(python3 "$RECIPE_DIR/scripts/discover.py" header "$SCRATCH/head.gz" "$key" "$etag" "$size" "$lm" "$tile")"; then
      continue
    fi
    ra="$(cut -f12 <<<"$row")"; dec="$(cut -f13 <<<"$row")"
    if ! python3 "$RECIPE_DIR/scripts/discover.py" sep "$OUT.part" "$ra" "$dec"; then
      continue
    fi
    printf '%s\n' "$row" >> "$OUT.part"
    echo "pick k=$k tile=$tile exptime=$(cut -f9 <<<"$row") glat=$(cut -f15 <<<"$row") size=$size"
    ok=1
    break
  done
  if (( ok == 0 )); then
    echo "FATAL no qualifying tile for slot k=$k" >&2
    exit 1
  fi
done
mv "$OUT.part" "$OUT"
echo "wrote $OUT rows=$(( $(wc -l < "$OUT") - 1 ))"
