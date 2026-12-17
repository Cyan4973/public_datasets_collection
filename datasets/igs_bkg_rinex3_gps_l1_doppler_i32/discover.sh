#!/usr/bin/env bash
# Resolve the pinned source list (sources.tsv) for igs_bkg_rinex3_gps_l1_doppler_i32.
#
# For each pinned 2025 day-of-year (060, 150, 240, 330) this script reads the
# BKG IGS Global Data Center obs/ day-directory listing, takes every
# receiver-derived daily 30-s mixed observation file
# (*_R_2025DDD0000_01D_30S_MO.crx.gz; stream-derived _S_ files are excluded),
# records HTTP HEAD Content-Length / Last-Modified / ETag, and fetches the first
# 16 KiB (one range GET) to classify the file from its CRINEX header and first
# epochs (scripts/discover_probe.py): GPS D1C declared or not, and whether the
# receiver writes Doppler on a coarse 1/256 Hz grid.
#
# Metadata only: listings, HEAD and 16 KiB range requests (about 20 MB total).
# Usage: bash discover.sh [output.tsv]   (default: stdout)
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
BASE="https://igs.bkg.bund.de/root_ftp/IGS/obs/2025"
DAYS="060 150 240 330"
UA="openzl-public-datasets-igs-obs-discover/1.0"
OUT="${1:-/dev/stdout}"
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT
mkdir -p "$TMP/prefix"

probe_one() {
  # args: doy filename ; retries the whole probe on transient failures
  local attempt
  for attempt in 1 2 3 4 5; do
    if probe_once "$1" "$2"; then return 0; fi
    sleep $((attempt * 5))
  done
  echo "probe failed after 5 attempts: $1 $2" >&2
  return 1
}

probe_once() {
  # args: doy filename ; writes doy filename size last_modified etag url
  local doy="$1" name="$2" url headers final size modified etag
  url="$BASE/$doy/$name"
  headers="$(curl --fail --silent --show-error --location --head --retry 5 --retry-delay 3 \
    --retry-all-errors --max-time 60 --user-agent "$UA" "$url" | tr -d '\r')"
  final="$(printf '%s\n' "$headers" | awk 'BEGIN{b=""} /^HTTP\//{b=""} {b=b $0 "\n"} END{printf "%s", b}')"
  size="$(printf '%s' "$final" | awk -F': ' 'tolower($1)=="content-length"{print $2}' | tail -1)"
  modified="$(printf '%s' "$final" | awk -F': ' 'tolower($1)=="last-modified"{print $2}' | tail -1)"
  etag="$(printf '%s' "$final" | awk -F': ' 'tolower($1)=="etag"{print $2}' | tail -1 | tr -d '"')"
  case "$size" in
    ''|*[!0-9]*) echo "no Content-Length for $url" >&2; return 1 ;;
  esac
  curl --fail --silent --show-error --location --retry 5 --retry-delay 3 --retry-all-errors --max-time 120 \
    --range 0-16383 --user-agent "$UA" --output "$TMP/prefix/$name" "$url"
  printf '%s\t%s\t%s\t%s\t%s\t%s\n' "$doy" "$name" "$size" "$modified" "$etag" "$url" > "$TMP/meta.$name"
}
export -f probe_one probe_once
export BASE UA TMP

: > "$TMP/jobs.txt"
for doy in $DAYS; do
  listing="$TMP/day_$doy.html"
  curl --fail --silent --show-error --location --retry 5 --retry-delay 3 \
    --max-time 120 --user-agent "$UA" --output "$listing" "$BASE/$doy/"
  grep -o "href=\"[A-Z0-9]\{9\}_R_2025${doy}0000_01D_30S_MO\.crx\.gz\"" "$listing" \
    | sed 's/^href="//; s/"$//' | sort -u | while read -r name; do
      printf '%s %s\n' "$doy" "$name" >> "$TMP/jobs.txt"
    done
done
echo "listed $(wc -l < "$TMP/jobs.txt") receiver-derived daily files" >&2

xargs -P 8 -n 2 bash -c 'probe_one "$0" "$1"' < "$TMP/jobs.txt"

while read -r doy name; do
  cat "$TMP/meta.$name"
done < "$TMP/jobs.txt" > "$TMP/listing.tsv"

python3 -I "$RECIPE_DIR/scripts/discover_probe.py" "$TMP/listing.tsv" "$TMP/prefix" > "$TMP/sources.tsv"
cat "$TMP/sources.tsv" > "$OUT"
awk -F'\t' 'NR>1{print $12}' "$TMP/sources.tsv" | sort | uniq -c >&2
