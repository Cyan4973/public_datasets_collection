#!/usr/bin/env bash
# Fetch the 2017 TA VKI channel listing (north of 54 N), the EarthScope
# data-license page and one full-2017 TA.<sta>.--.VKI miniSEED stream per pinned
# station (selection.tsv) from the NSF EarthScope FDSN web services.
set -euo pipefail

DATASET_ID="earthscope_ta_alaska_q330_soh_system_temperature_vki_i8"
REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DL_DIR="$DATA_ROOT/downloads/$DATASET_ID"
MSEED_DIR="$DL_DIR/mseed"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
SELECTION="$RECIPE_DIR/selection.tsv"
TOOL="$RECIPE_DIR/scripts/ta_vki_mseed.py"
BASE="${EARTHSCOPE_FDSNWS_BASE:-https://service.earthscope.org/fdsnws}"
LICENSE_URL="https://www.unavco.org/data/policies_forms/data-policy/data-license.html"
VKI_LISTING="$DL_DIR/ta_vki_2017_54n_channels.txt"
UA="openzl-public-datasets-collection/1.0 ($DATASET_ID)"
EXPECTED_STATIONS=109

mkdir -p "$MSEED_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT base=$BASE"

python3 -I "$TOOL" selftest

CURL=(curl --location --retry 10 --retry-delay 5 --retry-all-errors --speed-limit 1024 --speed-time 120
      --silent --show-error --user-agent "$UA")

# 1. channel metadata (sensor, scale, unit, rate, epochs) and license page
if [[ ! -s "$VKI_LISTING" ]]; then
  "${CURL[@]}" --fail --max-filesize 5000000 -o "$VKI_LISTING.part" \
    "$BASE/station/1/query?net=TA&cha=VKI&minlatitude=54&level=channel&format=text&starttime=2017-01-01&endtime=2018-01-01&nodata=404"
  head -1 "$VKI_LISTING.part" | grep -q '^#Network | Station' || { echo "bad station listing" >&2; rm -f "$VKI_LISTING.part"; exit 1; }
  mv "$VKI_LISTING.part" "$VKI_LISTING"
fi
python3 -I "$TOOL" check-station --vki-listing "$VKI_LISTING" --selection "$SELECTION"
if [[ ! -s "$DL_DIR/earthscope_data_license.html" ]]; then
  "${CURL[@]}" --fail --max-filesize 5000000 -o "$DL_DIR/earthscope_data_license.html.part" "$LICENSE_URL"
  # pinned license statement (tags stripped, whitespace collapsed)
  python3 -I - "$DL_DIR/earthscope_data_license.html.part" <<'PY' || { echo "license page no longer states CC BY 4.0" >&2; exit 1; }
import re, sys
text = " ".join(re.sub(r"<[^>]*>", " ", open(sys.argv[1], encoding="utf-8", errors="replace").read()).split())
quote = ("Effective immediately, all data originating from EarthScope operated facilities will be licensed "
         "under the Creative Commons Attribution 4.0 International License (CC BY 4.0)")
sys.exit(0 if quote in text else 1)
PY
  mv "$DL_DIR/earthscope_data_license.html.part" "$DL_DIR/earthscope_data_license.html"
fi

# 2. one dataselect request per pinned station-year (empty location code = loc=--)
MISSING="$DL_DIR/missing_stations.tsv"
n=0; fetched=0; cached=0; nodata=0; invalid=0; total=0
while IFS=$'\t' read -r sta _rest; do
  [[ "$sta" == "station" || -z "$sta" || "$sta" == \#* ]] && continue
  n=$((n + 1))
  out="$MSEED_DIR/TA.${sta}.--.VKI.2017.mseed"
  if [[ -e "$out" ]] && { [[ ! -s "$out" ]] || python3 -I "$TOOL" inspect --selection "$SELECTION" --mseed "$out" > /dev/null; }; then
    cached=$((cached + 1))
  else
    rm -f "$out" "$out.part"
    url="$BASE/dataselect/1/query?net=TA&sta=${sta}&loc=--&cha=VKI&starttime=2017-01-01T00:00:00&endtime=2018-01-01T00:00:00&nodata=404"
    # fdsnws-dataselect ignores HTTP Range (probed for the accepted VM1 recipe,
    # 2026-12-20), so curl -C - cannot resume a body; each station-year is only
    # ~3-6 MB, so an interrupted file is refetched whole. Completed files are kept
    # and re-validated, so a re-run resumes at station granularity. Stall-based
    # abort (--speed-limit/--speed-time), no --max-time.
    rc=0
    code="$("${CURL[@]}" --max-filesize 60000000 -o "$out.part" --write-out '%{http_code}' "$url")" || rc=$?
    if [[ "$rc" -ne 0 ]]; then
      # transport failure (stall, reset, truncated body): never cache it as missing
      echo "FATAL: $sta: curl exit $rc (HTTP $code); re-run refetches this station" >&2
      rm -f "$out.part"; exit 1
    fi
    case "$code" in
      200)
        # semantic check: every record is TA.<sta>.--.VKI, 0.1 sps, blockette 1000
        # encoding 10/11, big-endian words, Steim X0/Xn integrity, inside 2017, every
        # value in -128..127; a non-miniSEED (e.g. HTML error) or undecodable body is
        # recorded as missing
        if ! python3 -I "$TOOL" inspect --selection "$SELECTION" --mseed "$out.part"; then
          echo "MISSING $sta: invalid miniSEED payload ($(stat -c %s "$out.part") bytes) recorded as missing" >&2
          printf '%s\tinvalid_payload\t%s\n' "$sta" "$(date -Is)" >> "$MISSING"
          : > "$out.part"; invalid=$((invalid + 1))
        fi ;;
      404|204) : > "$out.part"; nodata=$((nodata + 1)); echo "no_data $sta (HTTP $code)"
               printf '%s\tno_data_http_%s\t%s\n' "$sta" "$code" "$(date -Is)" >> "$MISSING" ;;
      *) echo "FATAL: $sta: HTTP $code (transient? re-run resumes)" >&2; rm -f "$out.part"; exit 1 ;;
    esac
    mv "$out.part" "$out"
    fetched=$((fetched + 1))
    echo "[$n] fetched $(basename "$out") bytes=$(stat -c %s "$out")"
    sleep 1   # polite pacing between dataselect requests
  fi
  total=$((total + $(stat -c %s "$out")))
done < "$SELECTION"

[[ "$n" -eq "$EXPECTED_STATIONS" ]] || { echo "expected $EXPECTED_STATIONS pinned stations, found $n" >&2; exit 1; }
# many invalid payloads point at a decoder or service problem, not at missing stations
[[ "$invalid" -le 10 ]] || { echo "FATAL: $invalid invalid payloads in this run" >&2; exit 1; }
( cd "$DL_DIR" && find mseed -type f -name '*.mseed' | sort | xargs sha256sum > mseed.sha256 )
echo "station_years=$n fetched=$fetched cached=$cached no_data=$nodata invalid_payload=$invalid empty_markers=$(find "$MSEED_DIR" -name '*.mseed' -empty | wc -l) mseed_bytes=$total"
echo "bytes=$(du -sb "$DL_DIR" | cut -f1)"
echo "[$(date -Is)] download done dataset=$DATASET_ID"
