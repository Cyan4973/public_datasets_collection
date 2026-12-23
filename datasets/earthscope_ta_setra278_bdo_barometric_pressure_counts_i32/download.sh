#!/usr/bin/env bash
# Fetch the TA BDO response listing (StationXML, level=response), the EarthScope
# data-license page and the pinned TA.<sta>.EP.BDO station-days (selection.tsv)
# from the NSF EarthScope FDSN web services: one dataselect GET per station-day.
set -euo pipefail

DATASET_ID="earthscope_ta_setra278_bdo_barometric_pressure_counts_i32"
REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DL_DIR="$DATA_ROOT/downloads/$DATASET_ID"
MSEED_DIR="$DL_DIR/mseed"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
SELECTION="$RECIPE_DIR/selection.tsv"
TOOL="$RECIPE_DIR/scripts/ta_bdo_mseed.py"
BASE="${EARTHSCOPE_FDSNWS_BASE:-https://service.earthscope.org/fdsnws}"
LICENSE_URL="https://www.unavco.org/data/policies_forms/data-policy/data-license.html"
LISTING="$DL_DIR/ta_bdo_response.xml"
UA="openzl-public-datasets-collection/1.0 ($DATASET_ID)"

mkdir -p "$MSEED_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT base=$BASE"

python3 -I "$TOOL" selftest

# stall-based limits only (no --max-time); the service sometimes answers 5xx
# under load, so every error is retried
CURL=(curl --location --retry 10 --retry-delay 10 --retry-all-errors --speed-limit 1024 --speed-time 120
      --silent --show-error --user-agent "$UA")

# 1. channel response metadata (sensor, InstrumentPolynomial, rate, epochs) and license page
if [[ ! -s "$LISTING" ]]; then
  "${CURL[@]}" --fail --max-filesize 20000000 -o "$LISTING.part" \
    "$BASE/station/1/query?net=TA&cha=BDO&level=response&format=xml&nodata=404"
  grep -q '<FDSNStationXML' "$LISTING.part" || { echo "bad station response listing" >&2; rm -f "$LISTING.part"; exit 1; }
  mv "$LISTING.part" "$LISTING"
fi
python3 -I "$TOOL" check-station --listing "$LISTING" --selection "$SELECTION"
if [[ ! -s "$DL_DIR/earthscope_data_license.html" ]]; then
  "${CURL[@]}" --fail --max-filesize 5000000 -o "$DL_DIR/earthscope_data_license.html.part" "$LICENSE_URL"
  grep -q "Creative Commons Attribution 4.0 International" "$DL_DIR/earthscope_data_license.html.part" \
    || { echo "license page no longer states CC BY 4.0" >&2; exit 1; }
  mv "$DL_DIR/earthscope_data_license.html.part" "$DL_DIR/earthscope_data_license.html"
fi

# 2. one dataselect request per pinned station-day
expected="$(grep -cv -e '^station' -e '^#' -e '^$' "$SELECTION")"
n=0; fetched=0; cached=0; nodata=0; total=0
while IFS=$'\t' read -r sta day _rest; do
  [[ "$sta" == "station" || -z "$sta" || "$sta" == \#* ]] && continue
  n=$((n + 1))
  next="$(date -u -d "$day + 1 day" +%F)"
  out="$MSEED_DIR/TA.${sta}.EP.BDO.${day}.mseed"
  if [[ -e "$out" ]] && { [[ ! -s "$out" ]] || python3 -I "$TOOL" inspect --selection "$SELECTION" --mseed "$out" > /dev/null; }; then
    cached=$((cached + 1))
  else
    rm -f "$out" "$out.part"
    url="$BASE/dataselect/1/query?net=TA&sta=${sta}&loc=EP&cha=BDO&start=${day}T00:00:00&end=${next}T00:00:00&nodata=404"
    code=""
    for attempt in 1 2 3 4 5; do
      code="$("${CURL[@]}" --max-filesize 60000000 -o "$out.part" --write-out '%{http_code}' "$url" || true)"
      case "$code" in 200|204|404) break ;; esac
      echo "retry $attempt: $sta $day HTTP $code" >&2; rm -f "$out.part"; sleep 30
    done
    case "$code" in
      200)
        # semantic check: every record must be stream TA.<sta>.EP.BDO at exactly
        # 40 sps with blockette 1000 encoding 11 and pass the Steim2 X0/Xn check
        # (a text body such as the 361-byte no-data reply fails the SEED header
        # check); the day must hold at least one usable non-degenerate segment
        if ! python3 -I "$TOOL" inspect --selection "$SELECTION" --mseed "$out.part"; then
          echo "FATAL: $sta $day: invalid miniSEED payload" >&2; rm -f "$out.part"; exit 1
        fi ;;
      404|204) : > "$out.part"; nodata=$((nodata + 1)); echo "no_data $sta $day" ;;
      *) echo "FATAL: $sta $day: HTTP $code" >&2; rm -f "$out.part"; exit 1 ;;
    esac
    mv "$out.part" "$out"
    fetched=$((fetched + 1))
    echo "[$n/$expected] fetched $(basename "$out") bytes=$(stat -c %s "$out")"
  fi
  total=$((total + $(stat -c %s "$out")))
done < "$SELECTION"

[[ "$n" -eq "$expected" ]] || { echo "expected $expected pinned station-days, found $n" >&2; exit 1; }
( cd "$DL_DIR" && find mseed -type f -name '*.mseed' | sort | xargs sha256sum > mseed.sha256 )
echo "station_days=$n fetched=$fetched cached=$cached no_data=$nodata mseed_bytes=$total"
echo "bytes=$(du -sb "$DL_DIR" | cut -f1)"
echo "[$(date -Is)] download done dataset=$DATASET_ID"
