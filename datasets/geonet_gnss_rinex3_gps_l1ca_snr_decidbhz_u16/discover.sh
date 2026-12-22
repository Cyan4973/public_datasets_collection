#!/usr/bin/env bash
# Resolve the pinned source list (sources.tsv) for
# geonet_gnss_rinex3_gps_l1ca_snr_decidbhz_u16.
#
# For each pinned (year, day-of-year) below, list s3://geonet-open-data
# gnss/rinex/YYYY/DDD/ anonymously with S3 ListObjectsV2 (following
# continuation tokens), keep only the RINEX 3 long-name daily files
# <STA>00NZL_R_YYYYDDD0000_01D_30S_MO.rnx.gz (the RINEX 2 *.YYo.gz files in the
# same directories are ignored), record key / size / ETag / LastModified, and
# fetch the first 32 KiB of each object (one range GET) so that
# scripts/discover_probe.py can classify the header (RINEX 3.0x obs, receiver
# TRIMBLE NETR9 or TRIMBLE ALLOY, SIGNAL STRENGTH UNIT DBHZ, GPS S1C declared,
# 30-s interval, first epoch on the file day) and test the 0.1 dB-Hz lattice on
# the first epochs.
#
# Metadata only: listings plus one 32 KiB range request per file (~35 MB).
# Usage: bash discover.sh [output.tsv]   (default: stdout)
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
BUCKET="https://geonet-open-data.s3-ap-southeast-2.amazonaws.com"
DAYS="${DISCOVER_DAYS:-2019:060 2020:244 2022:152 2024:335}"
UA="openzl-public-datasets-geonet-gnss-discover/1.0"
OUT="${1:-/dev/stdout}"
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT
mkdir -p "$TMP/prefix"

probe_once() {
  # args: key ; writes the 32 KiB prefix
  curl --fail --silent --show-error --retry 5 --retry-delay 3 --retry-all-errors --max-time 120 \
    --range 0-32767 --user-agent "$UA" --output "$TMP/prefix/$(basename "$1")" "$BUCKET/$1"
}
export -f probe_once
export BUCKET UA TMP

: > "$TMP/listing.tsv"
for yd in $DAYS; do
  year="${yd%%:*}"; doy="${yd##*:}"
  prefix="gnss/rinex/$year/$doy/"
  list_cursor=""
  page=0
  while :; do
    page=$((page + 1))
    if [ -z "$list_cursor" ]; then
      curl --fail --silent --show-error --retry 5 --retry-delay 3 --max-time 120 \
        --user-agent "$UA" --get --data-urlencode "list-type=2" --data-urlencode "prefix=$prefix" \
        --output "$TMP/list.xml" "$BUCKET/"
    else
      curl --fail --silent --show-error --retry 5 --retry-delay 3 --max-time 120 \
        --user-agent "$UA" --get --data-urlencode "list-type=2" --data-urlencode "prefix=$prefix" \
        --data-urlencode "continuation-token=$list_cursor" --output "$TMP/list.xml" "$BUCKET/"
    fi
    list_cursor="$(python3 -I - "$TMP/list.xml" "$year" "$doy" "$BUCKET" 3>&1 >> "$TMP/listing.tsv" <<'PY'
import re, sys, xml.etree.ElementTree as ET
path, year, doy, bucket = sys.argv[1:5]
ns = {"s": "http://s3.amazonaws.com/doc/2006-03-01/"}
root = ET.parse(path).getroot()
pat = re.compile(r"^gnss/rinex/%s/%s/([A-Z0-9]{4}00NZL)_R_%s%s0000_01D_30S_MO\.rnx\.gz$" % (year, doy, year, doy))
for c in root.findall("s:Contents", ns):
    key = c.find("s:Key", ns).text
    m = pat.match(key)
    if not m:
        continue
    size = c.find("s:Size", ns).text
    etag = c.find("s:ETag", ns).text.strip('"')
    mod = c.find("s:LastModified", ns).text
    print("\t".join([year, doy, m.group(1), key, size, etag, mod, bucket + "/" + key]))
trunc = root.find("s:IsTruncated", ns).text == "true"
tok = root.find("s:NextContinuationToken", ns)
with open(3, "w") as out:
    out.write(tok.text if trunc and tok is not None else "")
PY
)"
    [ -n "$list_cursor" ] || break
  done
  echo "listed $year/$doy pages=$page files=$(awk -F'\t' -v y="$year" -v d="$doy" '$1==y && $2==d' "$TMP/listing.tsv" | wc -l)" >&2
done

cut -f4 "$TMP/listing.tsv" | xargs -P 8 -n 1 bash -c 'for a in 1 2 3 4 5; do probe_once "$0" && exit 0; sleep $((a*5)); done; echo "probe failed: $0" >&2; exit 1'

python3 -I "$RECIPE_DIR/scripts/discover_probe.py" "$TMP/listing.tsv" "$TMP/prefix" > "$TMP/sources.tsv"
cat "$TMP/sources.tsv" > "$OUT"
awk -F'\t' 'NR>1{print $16}' "$TMP/sources.tsv" | sort | uniq -c >&2
awk -F'\t' 'NR>1{print $9}' "$TMP/sources.tsv" | sort | uniq -c >&2
