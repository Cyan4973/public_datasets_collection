#!/usr/bin/env bash
# Pin the granule list for this recipe into sources.tsv (metadata only: one
# HEAD request per granule, no payload bytes).  Not part of the acquisition
# path; download.sh only reads the committed sources.tsv.
#
# Selection rule: NOAA-19 ascending-node PATMOS-x v05r03 daily L2b granules of
# 2015, every 7th day starting 2015-01-01 (day-of-year 1, 8, ..., 365), i.e.
# 53 granules.  All 365 NOAA-19 asc granules of 2015 carry the creation stamp
# c20170603 (checked against the access/2015/ directory listing on
# 2026-12-20), so explicit file names are used and no listing is needed.
#
# Output columns: date, file name, Content-Length, ETag (unquoted),
# Last-Modified.
set -euo pipefail
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
BASE="https://www.ncei.noaa.gov/data/avhrr-reflectance-cloud-properties-patmos-extended/access/2015"
OUT="$RECIPE_DIR/sources.tsv"
UA="openzl-public-datasets-patmosx/1.0"

tmp="$(mktemp)"
printf 'date\tname\tsize\tetag\tlast_modified\n' > "$tmp"
for doy in $(seq 1 7 365); do
  ymd="$(date -u -d "2015-01-01 +$((doy - 1)) days" +%Y%m%d)"
  name="patmosx_v05r03_NOAA-19_asc_d${ymd}_c20170603.nc"
  head="$(curl -fsSIL --retry 5 --retry-delay 5 --retry-all-errors --max-time 60 \
    --user-agent "$UA" "$BASE/$name" | tr -d '\r')"
  size="$(echo "$head" | awk 'tolower($1)=="content-length:"{v=$2} END{print v}')"
  etag="$(echo "$head" | awk 'tolower($1)=="etag:"{v=$2} END{print v}' | tr -d '"')"
  lm="$(echo "$head" | sed -n 's/^[Ll]ast-[Mm]odified: //p' | tail -n 1)"
  if [ -z "$size" ] || [ -z "$etag" ]; then
    echo "FATAL: HEAD for $name lacks Content-Length/ETag" >&2
    exit 1
  fi
  printf '%s\t%s\t%s\t%s\t%s\n' "$ymd" "$name" "$size" "$etag" "$lm" >> "$tmp"
  echo "$ymd $size $etag"
done
chmod 644 "$tmp"
mv "$tmp" "$OUT"
echo "wrote $OUT ($(($(wc -l < "$OUT") - 1)) granules)"
