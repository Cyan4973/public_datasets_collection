#!/usr/bin/env bash
# Metadata-only resolution of the pinned station-day files (not run by the
# pipeline; documents how sources.tsv was produced).
#   bash discover.sh <out_dir>
# 1. GET the TMS stations API (gzip, Digitraffic-User header).
# 2. HEAD lamraw_<tmsNumber>_24_<doy>.csv for every station on the four fixed
#    2024 dates in DOYS (403 = no file for that id/day; skipped).
# 3. scripts/select_sources.py turns heads.tsv into sources.tsv.
set -euo pipefail
OUT="${1:?usage: discover.sh <out_dir>}"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
UA="openzl-public-datasets-collection/1.0"
DOYS="73 164 255 346"   # 2024-03-13, 2024-06-12, 2024-09-11, 2024-12-11 (Wednesdays)
mkdir -p "$OUT"
curl -fsS --compressed --max-time 120 -H "Digitraffic-User: $UA" \
  -o "$OUT/stations.json" https://tie.digitraffic.fi/api/tms/v1/stations
python3 -I -c '
import json,sys
d=json.load(open(sys.argv[1]))
for f in d["features"]:
    p=f["properties"]; print(p["tmsNumber"])
' "$OUT/stations.json" | sort -n -u > "$OUT/tms_numbers.txt"
: > "$OUT/jobs.txt"
while read -r tms; do
  for doy in $DOYS; do echo "$tms $doy" >> "$OUT/jobs.txt"; done
done < "$OUT/tms_numbers.txt"
head_one() {
  local tms="$1" doy="$2" url hdr code size etag lm
  url="https://tie.digitraffic.fi/api/tms/v1/history/raw/lamraw_${tms}_24_${doy}.csv"
  hdr="$(curl -sS -I --max-time 60 --retry 3 -H "Digitraffic-User: openzl-public-datasets-collection/1.0" "$url" | tr -d '\r')"
  code="$(printf '%s\n' "$hdr" | awk '/^HTTP\/[0-9.]+ /{c=$2} END{print c}')"
  size="$(printf '%s\n' "$hdr" | awk -F': ' 'tolower($1)=="content-length"{s=$2} END{print s}')"
  etag="$(printf '%s\n' "$hdr" | awk -F': ' 'tolower($1)=="etag"{e=$2} END{print e}' | tr -d '"')"
  lm="$(printf '%s\n' "$hdr" | awk -F': ' 'tolower($1)=="last-modified"{l=$2} END{print l}')"
  printf '%s\t%s\t%s\t%s\t%s\t%s\n' "$tms" "$doy" "$code" "$size" "$etag" "$lm"
}
export -f head_one
xargs -P 8 -L 1 bash -c 'head_one "$0" "$1"' < "$OUT/jobs.txt" > "$OUT/heads.tsv"
python3 -I "$RECIPE_DIR/scripts/select_sources.py" \
  --stations "$OUT/stations.json" --heads "$OUT/heads.tsv" --out "$OUT/sources.tsv"
