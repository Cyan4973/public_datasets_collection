#!/usr/bin/env bash
# Fetch the TA BHZ channel listing, the EarthScope data-license page, the
# MUSTANG noise-pdf help page, and one MUSTANG noise-pdf v1 text response per
# pinned station-year (selection.tsv: TA.<sta>.--.BHZ.M, calendar year).
set -euo pipefail

DATASET_ID="earthscope_mustang_ta_bhz_noise_pdf_hits_u16"
REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DL_DIR="$DATA_ROOT/downloads/$DATASET_ID"
RESP_DIR="$DL_DIR/responses"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
SELECTION="$RECIPE_DIR/selection.tsv"
TOOL="$RECIPE_DIR/scripts/mustang_pdf.py"
MUSTANG="${MUSTANG_BASE:-https://service.earthscope.org/mustang}"
FDSNWS="${EARTHSCOPE_FDSNWS_BASE:-https://service.earthscope.org/fdsnws}"
LICENSE_URL="https://www.unavco.org/data/policies_forms/data-policy/data-license.html"
HELP_URL="$MUSTANG/noise-pdf/docs/1/help/"
LISTING="$DL_DIR/ta_bhz_channels.txt"
UA="openzl-public-datasets-collection/1.0 ($DATASET_ID)"
EXPECTED_ROWS=2566
SLEEP_S="${MUSTANG_SLEEP_S:-0.25}"
MAX_INVALID=25

mkdir -p "$RESP_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT mustang=$MUSTANG"

python3 -I "$TOOL" selftest

# Every response is small (~60-160 KB) and generated on the fly from the
# MUSTANG database, so there is nothing to resume within a file: a stall
# (< 1 KB/s for 120 s) aborts and curl retries transient errors (408/429/5xx,
# timeouts). Re-runs skip responses already present and valid.
CURL=(curl --location --retry 6 --retry-delay 10 --retry-connrefused --connect-timeout 30
      --speed-limit 1024 --speed-time 120 --silent --show-error --user-agent "$UA")

# 1. metadata: channel listing (compared with the pinned selection), license, service help
if [[ ! -s "$LISTING" ]]; then
  "${CURL[@]}" --fail --max-filesize 20000000 -o "$LISTING.part" \
    "$FDSNWS/station/1/query?net=TA&cha=BHZ&level=channel&format=text&nodata=404"
  head -1 "$LISTING.part" | grep -q '^#Network | Station | Location | Channel' \
    || { echo "bad station listing" >&2; rm -f "$LISTING.part"; exit 1; }
  mv "$LISTING.part" "$LISTING"
fi
python3 -I "$TOOL" check-listing --listing "$LISTING" --selection "$SELECTION"
if [[ ! -s "$DL_DIR/earthscope_data_license.html" ]]; then
  "${CURL[@]}" --fail --max-filesize 5000000 -o "$DL_DIR/earthscope_data_license.html.part" "$LICENSE_URL"
  grep -q "Creative Commons Attribution 4.0 International" "$DL_DIR/earthscope_data_license.html.part" \
    || { echo "license page no longer states CC BY 4.0" >&2; exit 1; }
  mv "$DL_DIR/earthscope_data_license.html.part" "$DL_DIR/earthscope_data_license.html"
fi
if [[ ! -s "$DL_DIR/noise_pdf_help.html" ]]; then
  "${CURL[@]}" --fail --max-filesize 5000000 -o "$DL_DIR/noise_pdf_help.html.part" "$HELP_URL"
  grep -q "1/8 octave intervals" "$DL_DIR/noise_pdf_help.html.part" \
    || { echo "noise-pdf help page no longer documents 1/8-octave x 1 dB binning" >&2; exit 1; }
  mv "$DL_DIR/noise_pdf_help.html.part" "$DL_DIR/noise_pdf_help.html"
fi

# 2. one noise-pdf request per pinned station-year
MISSING="$DL_DIR/missing_station_years.tsv"
INVALID_DIR="$DL_DIR/invalid_bodies"
n=0; fetched=0; cached=0; nodata=0; invalid=0
while IFS=$'\t' read -r sta year _rest; do
  [[ "$sta" == "station" || -z "$sta" || "$sta" == \#* ]] && continue
  n=$((n + 1))
  out="$RESP_DIR/TA.${sta}.--.BHZ.M.${year}.txt"
  if [[ -e "$out" ]] && { [[ ! -s "$out" ]] || python3 -I "$TOOL" inspect --file "$out" --year "$year" 2> /dev/null; }; then
    cached=$((cached + 1))
    continue
  fi
  rm -f "$out" "$out.part"
  url="$MUSTANG/noise-pdf/1/query?target=TA.${sta}.--.BHZ.M&starttime=${year}-01-01&endtime=$((year + 1))-01-01&format=text"
  ok=0
  for attempt in 1 2; do
    code="$("${CURL[@]}" --max-filesize 20000000 -o "$out.part" --write-out '%{http_code}' "$url" || true)"
    case "$code" in
      200)
        # semantic check: '#' header with start/end inside the year, the column
        # header, 3 comma fields per row, ascending frequencies, ascending power
        # within each frequency, hits >= 1; HTML/'Error' bodies are refused
        if [[ -s "$out.part" ]] && python3 -I "$TOOL" inspect --file "$out.part" --year "$year"; then
          mv "$out.part" "$out"; ok=1; break
        fi
        echo "invalid body for $sta $year (attempt $attempt, $(stat -c %s "$out.part" 2>/dev/null || echo 0) bytes)" >&2
        sleep 10 ;;
      404|204)
        : > "$out"; ok=2; rm -f "$out.part"; break ;;
      *)
        echo "FATAL: $sta $year: HTTP $code after retries (transient? re-run resumes)" >&2
        rm -f "$out.part"; exit 1 ;;
    esac
  done
  case "$ok" in
    1) fetched=$((fetched + 1)) ;;
    2) nodata=$((nodata + 1)); printf '%s\t%s\tno_data_http_%s\t%s\n' "$sta" "$year" "$code" "$(date -Is)" >> "$MISSING"
       echo "no_data $sta $year (HTTP $code)" ;;
    *) invalid=$((invalid + 1)); mkdir -p "$INVALID_DIR"; mv "$out.part" "$INVALID_DIR/$(basename "$out")" 2>/dev/null || true
       printf '%s\t%s\tinvalid_payload\t%s\n' "$sta" "$year" "$(date -Is)" >> "$MISSING"
       # do not mark as present: a re-run retries it
       if [[ "$invalid" -gt "$MAX_INVALID" ]]; then echo "FATAL: more than $MAX_INVALID invalid payloads" >&2; exit 1; fi ;;
  esac
  if (( (fetched + nodata) % 50 == 0 )); then
    echo "[$(date -Is)] progress row=$n fetched=$fetched cached=$cached no_data=$nodata invalid=$invalid"
  fi
  sleep "$SLEEP_S"
done < "$SELECTION"

[[ "$n" -eq "$EXPECTED_ROWS" ]] || { echo "expected $EXPECTED_ROWS pinned station-years, found $n" >&2; exit 1; }
if [[ "$invalid" -gt 0 ]]; then
  echo "FATAL: $invalid station-years returned invalid bodies (kept under invalid_bodies/); re-run download.sh to retry them" >&2
  exit 1
fi
# pinned response list: sha256, bytes, file name (build.sh refuses files that differ)
( cd "$RESP_DIR" && find . -maxdepth 1 -type f -name 'TA.*.txt' -printf '%f\n' | sort | while read -r f; do
    printf '%s\t%s\t%s\n' "$(sha256sum "$f" | cut -d' ' -f1)" "$(stat -c %s "$f")" "$f"
  done ) > "$DL_DIR/responses.tsv.part"
mv "$DL_DIR/responses.tsv.part" "$DL_DIR/responses.tsv"
echo "station_years=$n fetched=$fetched cached=$cached no_data=$nodata empty_markers=$(find "$RESP_DIR" -name '*.txt' -empty | wc -l)"
echo "bytes=$(du -sb "$DL_DIR" | cut -f1)"
echo "[$(date -Is)] download done dataset=$DATASET_ID"
