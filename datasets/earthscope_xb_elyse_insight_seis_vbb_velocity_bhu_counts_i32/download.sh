#!/usr/bin/env bash
# Fetch the XB.ELYSE.02.BHU channel listing, the DataCite record of the network
# DOI (license check) and the pinned UTC days (selection.tsv) of InSight SEIS
# VBB U-axis velocity from the NSF EarthScope FDSN web services: one
# dataselect GET per UTC day.
set -euo pipefail

DATASET_ID="earthscope_xb_elyse_insight_seis_vbb_velocity_bhu_counts_i32"
REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DL_DIR="$DATA_ROOT/downloads/$DATASET_ID"
MSEED_DIR="$DL_DIR/mseed"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
SELECTION="$RECIPE_DIR/selection.tsv"
TOOL="$RECIPE_DIR/scripts/insight_bhu_mseed.py"
BASE="${EARTHSCOPE_FDSNWS_BASE:-https://service.earthscope.org/fdsnws}"
DATACITE_URL="https://api.datacite.org/dois/10.18715/SEIS.INSIGHT.XB_2016"
LISTING="$DL_DIR/xb_elyse_02_bhu_channels.txt"
UA="openzl-public-datasets-collection/1.0 ($DATASET_ID)"

mkdir -p "$MSEED_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT base=$BASE"

python3 -I "$TOOL" selftest

CURL=(curl --location --retry 10 --retry-delay 5 --retry-all-errors --speed-limit 1024 --speed-time 120
      --silent --show-error --user-agent "$UA")

# 1. channel metadata (sensor, gain, rate) and license record
if [[ ! -s "$LISTING" ]]; then
  "${CURL[@]}" --fail --max-filesize 5000000 -o "$LISTING.part" \
    "$BASE/station/1/query?net=XB&sta=ELYSE&loc=02&cha=BHU&level=channel&format=text&nodata=404"
  head -1 "$LISTING.part" | grep -q '^#Network | Station' || { echo "bad station listing" >&2; rm -f "$LISTING.part"; exit 1; }
  mv "$LISTING.part" "$LISTING"
fi
python3 -I "$TOOL" check-station --listing "$LISTING" --selection "$SELECTION"
if [[ ! -s "$DL_DIR/datacite_xb_2016.json" ]]; then
  "${CURL[@]}" --fail --max-filesize 5000000 -o "$DL_DIR/datacite_xb_2016.json.part" "$DATACITE_URL"
  python3 -I - "$DL_DIR/datacite_xb_2016.json.part" <<'PY'
import json, sys
a = json.load(open(sys.argv[1], encoding="utf-8"))["data"]["attributes"]
ids = {r.get("rightsIdentifier", "").lower() for r in a.get("rightsList", [])}
title = a["titles"][0]["title"]
if "cc-by-4.0" not in ids or title != "SEIS raw data, Insight Mission":
    sys.exit(f"DataCite record no longer states CC BY 4.0 for the SEIS raw data: {title!r} {ids}")
print(f"license ok: {title!r} rightsIdentifier cc-by-4.0, publisher {a['publisher']!r}")
PY
  mv "$DL_DIR/datacite_xb_2016.json.part" "$DL_DIR/datacite_xb_2016.json"
fi

# 2. one dataselect request per pinned UTC day
n=0; fetched=0; cached=0; nodata=0; total=0
while IFS=$'\t' read -r slot day _rest; do
  [[ "$slot" == "slot" || -z "$slot" || "$slot" == \#* ]] && continue
  n=$((n + 1))
  next="$(date -u -d "$day + 1 day" +%F)"
  out="$MSEED_DIR/XB.ELYSE.02.BHU.${day}.mseed"
  if [[ -e "$out" ]] && { [[ ! -s "$out" ]] || python3 -I "$TOOL" inspect --selection "$SELECTION" --mseed "$out" > /dev/null; }; then
    cached=$((cached + 1))
  else
    rm -f "$out" "$out.part"
    url="$BASE/dataselect/1/query?net=XB&sta=ELYSE&loc=02&cha=BHU&start=${day}T00:00:00&end=${next}T00:00:00&nodata=404"
    code="$("${CURL[@]}" --max-filesize 60000000 -o "$out.part" --write-out '%{http_code}' "$url" || true)"
    case "$code" in
      200)
        # semantic check: decode every record (stream XB.ELYSE.02.BHU, exactly 20 sps,
        # blockette 1000 encoding 11/3, Steim2 X0/Xn) and check the day window
        if ! python3 -I "$TOOL" inspect --selection "$SELECTION" --mseed "$out.part"; then
          echo "FATAL: $day: invalid miniSEED payload" >&2; rm -f "$out.part"; exit 1
        fi ;;
      404|204) : > "$out.part"; nodata=$((nodata + 1)); echo "no_data $day (HTTP $code)" ;;
      *) echo "FATAL: $day: HTTP $code" >&2; rm -f "$out.part"; exit 1 ;;
    esac
    mv "$out.part" "$out"
    fetched=$((fetched + 1))
    echo "[$n] fetched $(basename "$out") bytes=$(stat -c %s "$out")"
  fi
  total=$((total + $(stat -c %s "$out")))
done < "$SELECTION"

EXPECTED_DAYS="$(grep -cv -e '^slot' -e '^#' -e '^$' "$SELECTION")"
[[ "$n" -eq "$EXPECTED_DAYS" ]] || { echo "expected $EXPECTED_DAYS pinned days, found $n" >&2; exit 1; }
( cd "$DL_DIR" && find mseed -type f -name '*.mseed' | sort | xargs sha256sum > mseed.sha256 )
echo "days=$n fetched=$fetched cached=$cached no_data=$nodata mseed_bytes=$total"
echo "bytes=$(du -sb "$DL_DIR" | cut -f1)"
echo "[$(date -Is)] download done dataset=$DATASET_ID"
