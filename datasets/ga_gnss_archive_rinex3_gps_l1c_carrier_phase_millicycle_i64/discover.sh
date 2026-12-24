#!/usr/bin/env bash
# Resolve the pinned source list (sources.tsv) for
# ga_gnss_archive_rinex3_gps_l1c_carrier_phase_millicycle_i64.
#
# 1. Read the GA site-log API (https://gws.geodesy.ga.gov.au/corsSites, 3 pages of
#    1000) and select the PUBLIC sites with an open ARGN or AuScope tenancy whose
#    open tenancies are all GA / international networks (no state or commercial
#    CORS network); see scripts/discover_probe.py `stations`.
# 2. For each station ask the anonymous GA GNSS Data Archive API
#    (https://data.gnss.ga.gov.au/api/v2/rinexFiles, stationId, filePeriod=01D,
#    rinexVersion=3, fileType=obs) for 2025-07-01 (doy 182). The API also
#    returns the next day, so only the entry named
#    <SITE>NNCCC_R_20251820000_01D_30S_MO.crx.gz is kept. Its fileSize, S3
#    versionId and fileId are recorded; the presigned URL (1 h expiry) is not.
# 3. Fetch the first 32 KiB of each file (one range GET) and classify the
#    CRINEX header: GPS L1C and C1C declared, 30-s interval.
#
# Metadata only: about 210 small JSON requests and 32 KiB range GETs (~7 MB).
# Usage: bash discover.sh [output.tsv]   (default: stdout)
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
API="https://data.gnss.ga.gov.au/api/v2/rinexFiles"
SITES="https://gws.geodesy.ga.gov.au/corsSites"
DAY_START="2025-07-01T00%3A00%3A00Z"
DAY_END="2025-07-02T00%3A00%3A00Z"
FILE_DAY="20251820000"
UA="openzl-public-datasets-ga-gnss-discover/1.0"
OUT="${1:-/dev/stdout}"
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT
mkdir -p "$TMP/prefix" "$TMP/api" "$TMP/meta"

for p in 0 1 2; do
  curl --fail --silent --show-error --retry 5 --retry-delay 5 --retry-all-errors --max-time 300 \
    --user-agent "$UA" --output "$TMP/sites$p.json" "$SITES?size=1000&page=$p"
done
python3 -I "$RECIPE_DIR/scripts/discover_probe.py" stations "$TMP"/sites[012].json > "$TMP/stations.tsv"
awk -F'\t' 'NR>1{print $4}' "$TMP/stations.tsv" | sort | uniq -c >&2
cp "$TMP/stations.tsv" "$RECIPE_DIR/stations.tsv"

probe_once() {
  # arg: station ; writes one listing row into $TMP/meta/<station>
  local sta="$1" json picked name size vid fid created modified status url code
  json="$TMP/api/$sta.json"
  # The API answers HTTP 404 with body [] when the station has no file in the window.
  code="$(curl --silent --show-error --max-time 120 --user-agent "$UA" --output "$json" \
    --write-out '%{http_code}' \
    "$API?stationId=$sta&startDate=$DAY_START&endDate=$DAY_END&filePeriod=01D&rinexVersion=3&fileType=obs" \
    || true)"
  if [ "$code" = "404" ] && [ "$(tr -d ' \n' < "$json")" = "[]" ]; then
    printf '%s\t\t\t\t\t\t\t%s\n' "$sta" "api 404 []: no daily RINEX 3 obs file in the window" > "$TMP/meta/$sta"
    return 0
  fi
  [ "$code" = "200" ] || return 1
  name="$(python3 -I -c 'import json,sys,re
d=json.load(open(sys.argv[1]))
n=[e["fileLocation"].split("?")[0].rsplit("/",1)[-1] for e in d if isinstance(d,list)]
n=[x for x in n if re.match(sys.argv[2]+r"[0-9]{2}[A-Z]{3}_R_"+sys.argv[3]+r"_01D_30S_MO\.crx\.gz$",x)]
print(n[0] if len(n)==1 else "")' "$json" "$sta" "$FILE_DAY")"
  if [ -z "$name" ]; then
    printf '%s\t\t\t\t\t\t\t%s\n' "$sta" "api returned no single daily obs file for doy 182" > "$TMP/meta/$sta"
    return 0
  fi
  picked="$(python3 -I "$RECIPE_DIR/scripts/discover_probe.py" pick "$json" "$sta" "$name")" || return 1
  IFS=$'\t' read -r size vid fid created modified status url <<< "$picked"
  curl --fail --silent --show-error --retry 5 --retry-delay 5 --retry-all-errors --max-time 120 \
    --range 0-32767 --user-agent "$UA" --output "$TMP/prefix/$name" "$url" || return 1
  printf '%s\t%s\t%s\t%s\t%s\t%s\t%s\n' "$sta" "$name" "$size" "$vid" "$fid" "$created" "$modified" \
    > "$TMP/meta/$sta"
}

probe_one() {
  local attempt
  for attempt in 1 2 3 4 5; do
    if probe_once "$1"; then return 0; fi
    sleep $((attempt * 5))
  done
  echo "probe failed after 5 attempts: $1" >&2
  return 1
}
export -f probe_one probe_once
export API DAY_START DAY_END FILE_DAY UA TMP RECIPE_DIR

awk -F'\t' 'NR>1 && $4=="candidate"{print $1}' "$TMP/stations.tsv" > "$TMP/jobs.txt"
echo "probing $(wc -l < "$TMP/jobs.txt") candidate stations" >&2
xargs -P 6 -n 1 bash -c 'probe_one "$0"' < "$TMP/jobs.txt"

while read -r sta; do cat "$TMP/meta/$sta"; done < "$TMP/jobs.txt" > "$TMP/listing.tsv"
python3 -I "$RECIPE_DIR/scripts/discover_probe.py" classify "$TMP/listing.tsv" "$TMP/prefix" > "$TMP/sources.tsv"
cat "$TMP/sources.tsv" > "$OUT"
awk -F'\t' 'NR>1{print $15}' "$TMP/sources.tsv" | sort | uniq -c >&2
awk -F'\t' 'NR>1 && $15=="keep"{n++; b+=$3} END{print "keep files=" n " bytes=" b}' "$TMP/sources.tsv" >&2
