#!/usr/bin/env bash
# Resolve the pinned source list (sources.tsv) for
# geonet_dart_bpr_raw_water_pressure_kpa_f64.
#
# 1. List s3://geonet-open-data time-series/tilde/v1/domain=dart/ with a '/'
#    delimiter to enumerate the DART stations (station=NZA ... station=NZL).
# 2. For each station, list name=water-pressure/ recursively (ListObjectsV2,
#    following continuation tokens) and keep only the tilde monthly objects
#      .../name=water-pressure/sensorcode=<NN>/method=raw/aspect=nil/start=YYYY-MM-01/
#        dart.<STA>.water-pressure.<NN>.raw.nil.kPa.kPa.YYYY-MM-01T00:00:00Z.csv.gz
#    whose sensorcode is 40 or 41 (SENSORCODES below; the screened regime;
#    later deployments 42/43 are deliberately excluded) and whose month is
#    January or July (MONTHS below). Other names
#    (water-height, water-height-detided, water-temperature) and any
#    non-raw method are never listed or selected.
# 3. Record station, sensorcode, month, key, Size, ETag (single-part MD5),
#    LastModified and URL.
#
# Metadata only (listing XML, < 1 MB). Usage: bash discover.sh [output.tsv]
set -euo pipefail

BUCKET="https://geonet-open-data.s3-ap-southeast-2.amazonaws.com"
ROOT="time-series/tilde/v1/domain=dart/"
MONTHS="${DISCOVER_MONTHS:-01 07}"
SENSORCODES="${DISCOVER_SENSORCODES:-40 41}"
UA="openzl-public-datasets-geonet-dart-discover/1.0"
OUT="${1:-/dev/stdout}"
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT

list_page() {
  # args: prefix delimiter cursor -> $TMP/list.xml
  local args=(--get --data-urlencode "list-type=2" --data-urlencode "prefix=$1")
  [ -n "$2" ] && args+=(--data-urlencode "delimiter=$2")
  [ -n "$3" ] && args+=(--data-urlencode "continuation-token=$3")
  curl --fail --silent --show-error --retry 5 --retry-delay 3 --max-time 120 \
    --user-agent "$UA" "${args[@]}" --output "$TMP/list.xml" "$BUCKET/"
}

list_page "$ROOT" "/" ""
stations="$(python3 -I - "$TMP/list.xml" <<'PY'
import re, sys, xml.etree.ElementTree as ET
ns = {"s": "http://s3.amazonaws.com/doc/2006-03-01/"}
root = ET.parse(sys.argv[1]).getroot()
assert root.find("s:IsTruncated", ns).text == "false"
for p in root.findall("s:CommonPrefixes/s:Prefix", ns):
    m = re.fullmatch(r"time-series/tilde/v1/domain=dart/station=([A-Z0-9]+)/", p.text)
    if m:
        print(m.group(1))
PY
)"
echo "stations: $(echo $stations)" >&2

: > "$TMP/rows.tsv"
for sta in $stations; do
  prefix="${ROOT}station=$sta/name=water-pressure/"
  cursor=""
  while :; do
    list_page "$prefix" "" "$cursor"
    cursor="$(python3 -I - "$TMP/list.xml" "$sta" "$BUCKET" "$MONTHS" "$SENSORCODES" 3>&1 >> "$TMP/rows.tsv" <<'PY'
import os, re, sys, xml.etree.ElementTree as ET
path, sta, bucket, months, codes = sys.argv[1], sys.argv[2], sys.argv[3], sys.argv[4].split(), sys.argv[5].split()
ns = {"s": "http://s3.amazonaws.com/doc/2006-03-01/"}
root = ET.parse(path).getroot()
pat = re.compile(
    r"time-series/tilde/v1/domain=dart/station=%s/name=water-pressure/sensorcode=(\d+)/method=raw/aspect=nil/"
    r"start=(\d{4})-(\d{2})-01/dart\.%s\.water-pressure\.\1\.raw\.nil\.kPa\.kPa\.\2-\3-01T00:00:00Z\.csv\.gz" % (sta, sta))
for c in root.findall("s:Contents", ns):
    key = c.find("s:Key", ns).text
    m = pat.fullmatch(key)
    if not m:
        print("note: skipping non-matching key %s" % key, file=sys.stderr)
        continue
    code, year, month = m.groups()
    if month not in months or code not in codes:
        continue
    etag = c.find("s:ETag", ns).text.strip('"')
    print("\t".join([sta, code, "%s-%s" % (year, month), key, c.find("s:Size", ns).text, etag,
                     c.find("s:LastModified", ns).text, "%s/%s" % (bucket, key)]))
trunc = root.find("s:IsTruncated", ns).text == "true"
tok = root.find("s:NextContinuationToken", ns)
with os.fdopen(3, "w") as fd:
    fd.write(tok.text if trunc and tok is not None else "")
PY
)"
    [ -n "$cursor" ] || break
  done
done

{
  printf 'station\tsensorcode\tmonth\tkey\tsize_bytes\tetag\tlast_modified\turl\n'
  sort -t$'\t' -k1,1 -k3,3 -k2,2 "$TMP/rows.tsv"
} > "$OUT"
echo "rows: $(wc -l < "$TMP/rows.tsv") bytes: $(awk -F'\t' '{s+=$5} END{print s}' "$TMP/rows.tsv")" >&2
