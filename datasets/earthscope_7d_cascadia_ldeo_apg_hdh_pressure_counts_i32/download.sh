#!/usr/bin/env bash
# Fetch, from the NSF EarthScope (formerly IRIS DMC) FDSN web services, one
# complete UTC day of channel 7D.<sta>..HDH (LDEO absolute pressure gauge,
# 125 sps, Steim2 miniSEED) for each of the 20 stations pinned in
# selection.tsv, plus the 7D HDH channel listing, the EarthScope data-license
# page and the DataCite record of the network DOI 10.7914/SN/7D_2011.
#
# The fdsnws availability service is retired, so completeness is checked on
# the payload itself: for each station the pinned candidate days are tried in
# order and the first one that decodes to exactly 10,800,000 samples on one
# continuous chain of records (each starting within 0.2 ms of where the previous
# one ended; the logger re-stamps record starts by single 0.1 ms ticks as its
# clock drifts) and passes the degeneracy screen is kept. Valid
# but incomplete days are deleted and recorded in rejected_v2.tsv (so re-runs do
# not fetch them again); invalid payloads (not miniSEED, foreign stream, wrong
# encoding or rate, Steim2 X0/Xn failure) are fatal. chosen.tsv records the
# kept day, byte size and sha256 for build.sh/verify.sh.
set -euo pipefail

DATASET_ID="earthscope_7d_cascadia_ldeo_apg_hdh_pressure_counts_i32"
REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DL_DIR="$DATA_ROOT/downloads/$DATASET_ID"
MSEED_DIR="$DL_DIR/mseed"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
SELECTION="$RECIPE_DIR/selection.tsv"
TOOL="$RECIPE_DIR/scripts/apg.py"
BASE="${EARTHSCOPE_FDSNWS_BASE:-https://service.earthscope.org/fdsnws}"
LICENSE_URL="https://www.unavco.org/data/policies_forms/data-policy/data-license.html"
DATACITE_URL="https://api.datacite.org/dois/10.7914/SN/7D_2011"
LISTING="$DL_DIR/7d_hdh_channels.txt"
# rejected_v2.tsv: v1 (rejected.tsv) came from a fixed-lattice assembler that
# wrongly rejected days with single-tick clock re-stamps; it is discarded.
REJECTED="$DL_DIR/rejected_v2.tsv"
CHOSEN="$DL_DIR/chosen.tsv"
MIN_STATIONS="${MIN_STATIONS:-18}"
UA="openzl-public-datasets-collection/1.0 ($DATASET_ID)"

mkdir -p "$MSEED_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT base=$BASE"

python3 -I "$TOOL" selftest

# Stall-based limits only (no --max-time on the day pulls). dataselect bodies
# are generated per request (chunked transfer, no byte-range support), so a
# partial body cannot be resumed with -C -; a failed transfer restarts from
# zero, which is cheap (~21-24 MB per station-day).
CURL=(curl --location --retry 10 --retry-delay 15 --retry-all-errors --speed-limit 1024 --speed-time 120
      --silent --show-error --user-agent "$UA")
# Day pulls: no curl-internal retry (a retried partial body must never be
# appended to); the loop below refetches the whole day from scratch instead.
CURL_DAY=(curl --location --speed-limit 1024 --speed-time 120 --silent --show-error --user-agent "$UA")

fetch_small() {  # url out must_contain
  local url="$1" out="$2" needle="$3"
  if [[ -s "$out" ]] && grep -q -- "$needle" "$out"; then echo "cache_hit $(basename "$out")"; return 0; fi
  rm -f "$out.part"
  "${CURL[@]}" --fail --max-time 600 --max-filesize 20000000 -o "$out.part" "$url"
  grep -q -- "$needle" "$out.part" || { echo "FATAL: $(basename "$out"): expected text '$needle' missing" >&2; exit 1; }
  mv "$out.part" "$out"
  echo "fetched $(basename "$out") bytes=$(stat -c %s "$out")"
}

# 1. metadata: channel listing (sensor, scale, rate, epochs), license, DOI record
fetch_small "$BASE/station/1/query?net=7D&cha=HDH&level=channel&format=text&nodata=404" "$LISTING" \
  "Parosci APG Pressure/LDEO_APG_logger|99.7254|"
python3 -I "$TOOL" check-station --listing "$LISTING" --selection "$SELECTION"
fetch_small "$LICENSE_URL" "$DL_DIR/earthscope_data_license.html" \
  "Creative Commons Attribution 4.0 International"
grep -q "no explicit license at all" "$DL_DIR/earthscope_data_license.html" \
  || { echo "FATAL: license page lacks the default-CC-BY clause for unlicensed provider data" >&2; exit 1; }
fetch_small "$DATACITE_URL" "$DL_DIR/datacite_10.7914_SN_7D_2011.json" \
  "Cascadia Initiative Community Experiment"

# 2. one complete station-day per pinned station
rm -f "$DL_DIR/rejected.tsv"
touch "$REJECTED"
n_sta=0; fetched=0; cached=0; rejected_now=0; missing=0
while IFS=$'\t' read -r sta _depth _lat _lon _dep _es _ee cands; do
  [[ "$sta" == "station" || -z "$sta" || "$sta" == \#* ]] && continue
  n_sta=$((n_sta + 1))
  got=""
  IFS=',' read -r -a days <<< "$cands"
  for day in "${days[@]}"; do
    out="$MSEED_DIR/7D.${sta}..HDH.${day}.mseed"
    if [[ -s "$out" ]]; then
      if python3 -I "$TOOL" inspect --selection "$SELECTION" --mseed "$out" --station "$sta" --day "$day" > /dev/null < /dev/null; then
        got="$day"; cached=$((cached + 1)); echo "cache_hit $sta $day"; break
      fi
      echo "cached $sta $day no longer passes inspection; refetching"; rm -f "$out"
    fi
    if grep -q -P "^${sta}\t${day}\t" "$REJECTED"; then
      echo "skip $sta $day (rejected earlier: $(grep -P "^${sta}\t${day}\t" "$REJECTED" | head -1 | cut -f3))"; continue
    fi
    next="$(date -u -d "$day + 1 day" +%F)"
    url="$BASE/dataselect/1/query?net=7D&sta=${sta}&cha=HDH&start=${day}T00:00:00&end=${next}T00:00:00&nodata=404"
    # A day is fetched up to 8 times. curl's %{http_code} still reads 200
    # when a chunked body is cut short, so the curl exit status is checked,
    # and a body that ends inside a record (inspect rc 4) is refetched too.
    code=""; rc=""; msg=""
    for attempt in 1 2 3 4 5 6 7 8; do
      rm -f "$out.part"
      set +e
      code="$("${CURL_DAY[@]}" --max-filesize 80000000 -o "$out.part" --write-out '%{http_code}' "$url" < /dev/null)"
      crc=$?
      set -e
      if [[ "$crc" -ne 0 ]]; then
        echo "retry $attempt: $sta $day curl exit $crc (HTTP ${code:-none})" >&2; code="curl_$crc"; sleep 30; continue
      fi
      [[ "$code" == 200 ]] || break
      set +e
      msg="$(python3 -I "$TOOL" inspect --selection "$SELECTION" --mseed "$out.part" --station "$sta" --day "$day" 2>&1 < /dev/null)"
      rc=$?
      set -e
      echo "$msg"
      [[ "$rc" -eq 4 ]] || break
      echo "retry $attempt: $sta $day truncated body" >&2; code="truncated"; sleep 30
    done
    case "$code" in
      200)
        case "$rc" in
          0) mv "$out.part" "$out"; got="$day"; fetched=$((fetched + 1))
             echo "fetched $(basename "$out") bytes=$(stat -c %s "$out")"; break ;;
          3) printf '%s\t%s\t%s\n' "$sta" "$day" "${msg#INCOMPLETE * * }" >> "$REJECTED"
             rejected_now=$((rejected_now + 1)); rm -f "$out.part" ;;
          *) echo "FATAL: $sta $day: invalid miniSEED payload" >&2; rm -f "$out.part"; exit 1 ;;
        esac ;;
      truncated) rm -f "$out.part"; printf '%s\t%s\t%s\n' "$sta" "$day" "truncated_body_8x" >> "$REJECTED"
                 rejected_now=$((rejected_now + 1)); echo "INCOMPLETE $sta $day: body truncated on 8 attempts" ;;
      204|404) rm -f "$out.part"; printf '%s\t%s\t%s\n' "$sta" "$day" "no_data_http_$code" >> "$REJECTED"
               rejected_now=$((rejected_now + 1)); echo "no_data $sta $day" ;;
      *) echo "FATAL: $sta $day: $code after 8 attempts" >&2; rm -f "$out.part"; exit 1 ;;
    esac
  done
  if [[ -z "$got" ]]; then
    missing=$((missing + 1)); echo "WARNING: $sta: no complete candidate day" >&2
  fi
done < "$SELECTION"

# 3. chosen.tsv in selection order (only complete days are ever kept on disk)
{
  printf 'station\tday\tbytes\tsha256\n'
  while IFS=$'\t' read -r sta _depth _lat _lon _dep _es _ee cands; do
    [[ "$sta" == "station" || -z "$sta" || "$sta" == \#* ]] && continue
    IFS=',' read -r -a days <<< "$cands"
    for day in "${days[@]}"; do
      f="$MSEED_DIR/7D.${sta}..HDH.${day}.mseed"
      if [[ -s "$f" ]]; then
        printf '%s\t%s\t%s\t%s\n' "$sta" "$day" "$(stat -c %s "$f")" "$(sha256sum "$f" | cut -d' ' -f1)"; break
      fi
    done
  done < "$SELECTION"
} > "$CHOSEN.part"
mv "$CHOSEN.part" "$CHOSEN"
kept=$(($(wc -l < "$CHOSEN") - 1))
echo "stations=$n_sta kept=$kept fetched=$fetched cached=$cached rejected_this_run=$rejected_now missing=$missing"
cat "$CHOSEN"
[[ "$kept" -ge "$MIN_STATIONS" ]] || { echo "FATAL: only $kept complete station-days (< $MIN_STATIONS)" >&2; exit 1; }
echo "bytes=$(du -sb "$DL_DIR" | cut -f1)"
echo "[$(date -Is)] download done dataset=$DATASET_ID"
