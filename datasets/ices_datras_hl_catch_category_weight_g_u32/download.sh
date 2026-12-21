#!/usr/bin/env bash
# Download the ICES DATRAS HL (length/catch) and HH (haul header) exchange
# zips for every (survey, year, quarter) pinned in resources.tsv (resolved by
# discover.sh from the DATRAS XML web services). Two GetDATRAS.aspx calls per
# survey-year-quarter (recordtype=HL, then recordtype=HH), sequential,
# throttled (DELAY seconds between calls), with retries. HH supplies the
# per-haul DataType (R/S/P = weights as recorded per haul, C = per-hour CPUE)
# that build/verify use to keep only raw per-haul weights.
#
# Response handling:
#   - HTTP 200 + 'PK\x03\x04' body:
#       HL validated by scripts/datras.py check-zip (single Table.csv member,
#       required HL header fields, every row is RecordType HL of the
#       requested survey/year/quarter, integer-formatted CatCatchWgt).
#       Accepted as HL_<survey>_<year>_Q<q>.zip.
#       HH validated by scripts/datras.py check-hh (single Table.csv member,
#       header fields RecordType Survey Year Quarter Country Ship Gear StNo
#       HaulNo DataType HaulDur, every row is RecordType HH of the requested
#       survey/year/quarter, unique haul key Country/Ship/Gear/StNo/HaulNo).
#       Accepted as HH_<survey>_<year>_Q<q>.zip.
#   - HTTP 204 / empty body: DATRAS has no rows of that record type for that
#     quarter; recorded with a <RT>_..zip.empty marker (allowed, counted).
#     Header-only zips are kept and counted too. More than 30% empty HL
#     quarters fails the run. A quarter with an HL zip but no HH zip is fatal.
#   - The 11-byte 'Bad Request' body (HTTP 400), any other non-PK body, or a
#     zip failing validation: rejected and retried; after MAX_TRIES the run
#     fails (re-running resumes, completed files are kept).
#
# DATRAS is periodically reprocessed (DateofCalculation column), so byte
# identity is not pinned: size, sha256, row count and max DateofCalculation
# of every HL zip go to downloads/<id>/inventory.tsv; size, sha256, row count
# and DataType counts of every HH zip go to downloads/<id>/inventory_hh.tsv;
# both are copied to logs/<id>/.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="ices_datras_hl_catch_category_weight_g_u32"
BASE_URL="https://datras.ices.dk/Data_products/Download/GetDATRAS.aspx"
PINS="$RECIPE_DIR/resources.tsv"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
UA="openzl-public-datasets-ices-datras/1.0"
DELAY="${DELAY:-1}"
MAX_TRIES="${MAX_TRIES:-6}"

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID base=$BASE_URL delay=${DELAY}s"

# fetch_one RT SURVEY YEAR QUARTER INVFILE
# Appends the validator's inventory line for a zip; sets last_status
# (zip|empty|failed), last_rows, last_bytes, last_cached.
fetch_one() {
  local rt="$1" survey="$2" year="$3" quarter="$4" inv="$5"
  local check name out url line code size part body try
  if [ "$rt" = "HL" ]; then check=check-zip; else check=check-hh; fi
  name="${rt}_${survey}_${year}_Q${quarter}.zip"
  out="$DOWNLOAD_DIR/$name"
  last_status=failed; last_rows=0; last_bytes=0; last_cached=0
  if [ -f "$out.empty" ] && [ "${FORCE_DOWNLOAD:-0}" != "1" ]; then
    last_status=empty; last_cached=1; return 0
  fi
  if [ -f "$out" ] && [ "${FORCE_DOWNLOAD:-0}" != "1" ]; then
    if line="$(python3 -I "$RECIPE_DIR/scripts/datras.py" "$check" --zip "$out" --survey "$survey" --year "$year" --quarter "$quarter")"; then
      printf '%s\n' "$line" >> "$inv"
      last_status=zip; last_rows="$(cut -f6 <<<"$line")"
      last_bytes="$(wc -c < "$out" | tr -d ' ')"; last_cached=1
      return 0
    fi
    echo "cached file $name failed validation; re-fetching"
    rm -f "$out"
  fi
  url="$BASE_URL?recordtype=$rt&survey=$survey&year=$year&quarter=$quarter"
  for try in $(seq 1 "$MAX_TRIES"); do
    sleep "$DELAY"
    part="$out.part"
    rm -f "$part" "$out.empty"
    code="$(curl --location --silent --show-error \
      --retry 5 --retry-delay 10 --retry-all-errors \
      --speed-limit 1024 --speed-time 120 --connect-timeout 60 \
      --user-agent "$UA" --output "$part" --write-out '%{http_code}' "$url" || echo "curl_err")"
    size=0; [ -f "$part" ] && size="$(wc -c < "$part" | tr -d ' ')"
    if [ "$code" = "204" ] || { [ "$code" = "200" ] && [ "$size" = "0" ]; }; then
      rm -f "$part"; : > "$out.empty"
      echo "empty $rt survey=$survey year=$year quarter=$quarter http=$code"
      last_status=empty; return 0
    fi
    if [ "$code" = "200" ] && [ "$(head -c 4 "$part" | od -An -tx1 | tr -d ' \n')" = "504b0304" ]; then
      if line="$(python3 -I "$RECIPE_DIR/scripts/datras.py" "$check" --zip "$part" --survey "$survey" --year "$year" --quarter "$quarter")"; then
        mv "$part" "$out"
        printf '%s\n' "$line" >> "$inv"
        echo "ok $rt $line"
        last_status=zip; last_rows="$(cut -f6 <<<"$line")"; last_bytes="$size"
        return 0
      fi
      echo "reject $rt survey=$survey year=$year quarter=$quarter try=$try: zip failed validation"
    else
      body=""; [ "$size" -le 64 ] && [ -f "$part" ] && body="$(tr -c '[:print:]' '?' < "$part")"
      echo "reject $rt survey=$survey year=$year quarter=$quarter try=$try http=$code bytes=$size body='$body'"
    fi
    rm -f "$part"
    sleep $((try * 10))
  done
  echo "FAILED $rt survey=$survey year=$year quarter=$quarter after $MAX_TRIES tries"
  last_status=failed
  return 0
}

INV="$DOWNLOAD_DIR/inventory.tsv"
INV_HH="$DOWNLOAD_DIR/inventory_hh.tsv"
printf 'survey\tyear\tquarter\tbytes\tsha256\thl_rows\tmax_dateofcalculation\n' > "$INV.new"
printf 'survey\tyear\tquarter\tbytes\tsha256\thh_rows\tdatatype_counts\n' > "$INV_HH.new"

n=0; failed=0; hh_missing=0
hl_fetched=0; hl_cached=0; hl_empty=0; hl_zero_rows=0; hl_bytes=0
hh_fetched=0; hh_cached=0; hh_empty=0; hh_bytes=0
while IFS=$'\t' read -r survey year quarter; do
  case "$survey" in ''|'#'*) continue ;; esac
  n=$((n + 1))
  fetch_one HL "$survey" "$year" "$quarter" "$INV.new"
  hl_status="$last_status"
  case "$last_status" in
    zip)
      hl_bytes=$((hl_bytes + last_bytes))
      if [ "$last_rows" = "0" ]; then hl_zero_rows=$((hl_zero_rows + 1)); fi
      if [ "$last_cached" = 1 ]; then hl_cached=$((hl_cached + 1)); else hl_fetched=$((hl_fetched + 1)); fi ;;
    empty) hl_empty=$((hl_empty + 1)) ;;
    *) failed=$((failed + 1)) ;;
  esac
  fetch_one HH "$survey" "$year" "$quarter" "$INV_HH.new"
  case "$last_status" in
    zip)
      hh_bytes=$((hh_bytes + last_bytes))
      if [ "$last_cached" = 1 ]; then hh_cached=$((hh_cached + 1)); else hh_fetched=$((hh_fetched + 1)); fi ;;
    empty)
      hh_empty=$((hh_empty + 1))
      if [ "$hl_status" = "zip" ]; then
        echo "MISSING HH survey=$survey year=$year quarter=$quarter: HL zip exists but HH returned no rows"
        hh_missing=$((hh_missing + 1))
      fi ;;
    *) failed=$((failed + 1)) ;;
  esac
done < "$PINS"

mv "$INV.new" "$INV"
mv "$INV_HH.new" "$INV_HH"
cp "$INV" "$LOG_DIR/inventory.$RUN_TS.tsv"
cp "$INV_HH" "$LOG_DIR/inventory_hh.$RUN_TS.tsv"
echo "[$(date -Is)] summary pinned=$n" \
  "HL: fetched=$hl_fetched cached=$hl_cached empty_204=$hl_empty header_only_zips=$hl_zero_rows zip_bytes=$hl_bytes" \
  "HH: fetched=$hh_fetched cached=$hh_cached empty_204=$hh_empty zip_bytes=$hh_bytes" \
  "total_zip_bytes=$((hl_bytes + hh_bytes)) failed=$failed hh_missing=$hh_missing"
if [ "$failed" -gt 0 ]; then
  echo "FATAL: $failed downloads failed; re-run download.sh to resume" >&2
  exit 1
fi
if [ "$hh_missing" -gt 0 ]; then
  echo "FATAL: $hh_missing quarters have HL rows but no HH haul headers; the DataType filter cannot be applied" >&2
  exit 1
fi
# Many listed quarters legitimately lack HL rows (HH/CA-only uploads, early
# NS-IBTS years), but a majority-empty run means DATRAS is degraded.
if [ $(( (hl_empty + hl_zero_rows) * 10 )) -gt $(( n * 3 )) ]; then
  echo "FATAL: $((hl_empty + hl_zero_rows)) of $n pinned quarters returned no HL rows (more than 30%); DATRAS may be degraded" >&2
  exit 1
fi
echo "[$(date -Is)] download done dataset=$DATASET_ID"
