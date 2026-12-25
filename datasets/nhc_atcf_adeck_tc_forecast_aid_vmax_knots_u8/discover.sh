#!/usr/bin/env bash
# Documents how sources.tsv was resolved (run 2026-12-24); prints a fresh table
# to stdout and does not modify the recipe. Metadata only: 21 directory
# listings and one HEAD request per file, no payload download.
#
#   bash discover.sh > /tmp/sources.new.tsv && diff sources.tsv /tmp/sources.new.tsv
#
# Selection: for each season 2005..2025, every listed a-deck
# a{al,ep}NNYYYY.dat.gz with NN in 01..49 (numbered tropical/subtropical
# cyclones; 50-79 internal, 80-89 test, 90-99 invests are excluded). Size is the
# HTTP Content-Length, last_modified the HTTP Last-Modified (UTC). The sha256
# column stays '-' until the realized download has been hashed
# ($DATA_DIR/logs/<id>/sha256_realized.tsv written by download.sh).
set -euo pipefail
BASE="https://ftp.nhc.noaa.gov/atcf/archive"
UA="openzl-public-datasets-nhc-atcf-discover/1.0"
printf 'year\tfile_name\tsize_bytes\tlast_modified_utc\tsha256\n'
for year in $(seq 2005 2025); do
  curl --globoff --fail --silent --show-error --max-time 120 --user-agent "$UA" "$BASE/$year/" \
    | grep -oE "href=\"a(al|ep)[0-4][0-9]$year\.dat\.gz\"" | sed 's/href="//;s/"//' | sort -u \
    | while read -r name; do
        hdr="$(curl --globoff --fail --silent --show-error --head --max-time 60 --user-agent "$UA" "$BASE/$year/$name" | tr -d '\r')"
        size="$(echo "$hdr" | awk 'BEGIN{IGNORECASE=1} /^content-length:/{print $2}')"
        lm="$(echo "$hdr" | sed -n 's/^[Ll]ast-[Mm]odified: //p')"
        lm_utc="$(date -u -d "$lm" +%Y-%m-%dT%H:%M:%SZ)"
        printf '%s\t%s\t%s\t%s\t-\n' "$year" "$name" "$size" "$lm_utc"
      done
done
