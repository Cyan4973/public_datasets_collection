#!/usr/bin/env bash
# Metadata-only discovery of the pinned BRO CPT sounding list (sources.tsv).
#
# POSTs half-month characteristics searches (registration window
# 2024-01-01..2024-06-30, cptStandard=ISO22476D1, qualityRegime=IMBRO, whole
# Netherlands bounding box) to the public BRO CPT API, then selects soundings
# that are registered, not under review, and penetrated >= 20.0 m
# (finalDepth - predrilledDepth). The result is written to sources.tsv in the
# recipe directory. download.sh only reads sources.tsv; it never re-runs the
# search, so the object list stays pinned even when the register changes.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="bro_cpt_iso22476_cone_resistance_f32"
SEARCH_URL="https://publiek.broservices.nl/sr/cpt/v1/characteristics/searches"
OUT_DIR="$DATA_ROOT/discovery/$DATASET_ID/searches"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
UA="openzl-public-datasets-bro-cpt-discovery/1.0"

mkdir -p "$OUT_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/discover.$RUN_TS.log" "$LOG_DIR/discover.latest.log") 2>&1
echo "[$(date -Is)] discovery start dataset=$DATASET_ID"

for month in 01 02 03 04 05 06; do
  last_day="$(date -d "2024-$month-01 +1 month -1 day" +%d)"
  for half in a b; do
    if [[ "$half" = a ]]; then begin="2024-$month-01"; end="2024-$month-15"
    else begin="2024-$month-16"; end="2024-$month-$last_day"; fi
    body="{\"registrationPeriod\":{\"beginDate\":\"$begin\",\"endDate\":\"$end\"},\"cptStandard\":\"ISO22476D1\",\"qualityRegime\":\"IMBRO\",\"area\":{\"boundingBox\":{\"lowerCorner\":{\"lat\":50.5,\"lon\":3.0},\"upperCorner\":{\"lat\":53.8,\"lon\":7.4}}}}"
    out="$OUT_DIR/search_${begin}_${end}.xml"
    code="$(curl --silent --show-error --globoff --retry 5 --retry-delay 5 --retry-all-errors \
      --max-time 300 --user-agent "$UA" -X POST -H 'Content-Type: application/json' \
      --data "$body" --output "$out.part" --write-out '%{http_code}' "$SEARCH_URL")"
    [[ "$code" = 200 ]] || { echo "search $begin..$end HTTP $code" >&2; exit 1; }
    mv "$out.part" "$out"
    echo "search $begin..$end bytes=$(stat -c %s "$out") docs=$(grep -o '<numberOfDocuments>[0-9]*' "$out" | head -1 | sed 's/.*>//')"
    sleep 1
  done
done

python3 -I "$RECIPE_DIR/scripts/bro_cpt.py" discover \
  --searches "$OUT_DIR" --out "$RECIPE_DIR/sources.tsv"

echo "[$(date -Is)] discovery done dataset=$DATASET_ID"
