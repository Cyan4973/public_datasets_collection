#!/usr/bin/env bash
# Download the ICES DATRAS CA (age / biological sample) exchange zips for every
# (survey, year, quarter) pinned in resources.tsv (resolved by discover.sh from
# the DATRAS XML web services). One GetDATRAS.aspx call per survey-year-quarter
# (recordtype=CA), sequential, throttled (DELAY seconds between calls), with
# retries.
#
# Response handling:
#   - HTTP 200 + 'PK\x03\x04' body: validated by scripts/datras_ca.py check-zip
#     (exactly one Table.csv member, required CA header fields, every row is
#     RecordType CA of the requested survey/year/quarter, every AgeRings cell
#     blank/NA or numeric-integral). Accepted as CA_<survey>_<year>_Q<q>.zip.
#   - HTTP 204 / empty body: DATRAS has no CA rows for that quarter; recorded
#     with a CA_..zip.empty marker (allowed, counted). More than 50% empty or
#     header-only quarters fails the run (DATRAS degraded).
#   - The 11-byte 'Bad Request' body (HTTP 400), an HTML page served with 200,
#     any other non-PK body, or a zip failing validation: rejected and retried;
#     after MAX_TRIES the run fails (re-running resumes, completed files kept).
#
# DATRAS is periodically reprocessed (DateofCalculation column) and the server
# rebuilds each zip on request, so byte identity is not pinned: size, sha256,
# row count, -9 count, blank/NA count, out-of-range count, max AgeRings and max
# DateofCalculation of every zip go to downloads/<id>/inventory.tsv and
# logs/<id>/inventory.<ts>.tsv.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="ices_datras_ca_otolith_age_rings_i8"
BASE_URL="https://datras.ices.dk/Data_products/Download/GetDATRAS.aspx"
PINS="$RECIPE_DIR/resources.tsv"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
UA="openzl-public-datasets-ices-datras/1.0"
DELAY="${DELAY:-1}"
MAX_TRIES="${MAX_TRIES:-6}"
CHECK=(python3 -I "$RECIPE_DIR/scripts/datras_ca.py" check-zip)

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID base=$BASE_URL delay=${DELAY}s pins=$(grep -vc '^#' "$PINS")"

INV="$DOWNLOAD_DIR/inventory.tsv"
printf 'survey\tyear\tquarter\tbytes\tsha256\tca_rows\tagerings_m9\tagerings_blank_na\tagerings_out_of_range\tmax_agerings\tmax_dateofcalculation\n' > "$INV.new"

n=0; failed=0; fetched=0; cached=0; empty=0; zero_rows=0; zip_bytes=0
while IFS=$'\t' read -r survey year quarter; do
  case "$survey" in ''|'#'*) continue ;; esac
  n=$((n + 1))
  name="CA_${survey}_${year}_Q${quarter}.zip"
  out="$DOWNLOAD_DIR/$name"
  if [ -f "$out.empty" ] && [ "${FORCE_DOWNLOAD:-0}" != "1" ]; then
    empty=$((empty + 1)); continue
  fi
  if [ -f "$out" ] && [ "${FORCE_DOWNLOAD:-0}" != "1" ]; then
    if line="$("${CHECK[@]}" --zip "$out" --survey "$survey" --year "$year" --quarter "$quarter")"; then
      printf '%s\n' "$line" >> "$INV.new"
      cached=$((cached + 1)); zip_bytes=$((zip_bytes + $(wc -c < "$out")))
      [ "$(cut -f6 <<<"$line")" = "0" ] && zero_rows=$((zero_rows + 1))
      continue
    fi
    echo "cached file $name failed validation; re-fetching"
    rm -f "$out"
  fi
  url="$BASE_URL?recordtype=CA&survey=$survey&year=$year&quarter=$quarter"
  ok=0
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
      echo "empty CA survey=$survey year=$year quarter=$quarter http=$code"
      empty=$((empty + 1)); ok=1; break
    fi
    if [ "$code" = "200" ] && [ "$(head -c 4 "$part" | od -An -tx1 | tr -d ' \n')" = "504b0304" ]; then
      if line="$("${CHECK[@]}" --zip "$part" --survey "$survey" --year "$year" --quarter "$quarter")"; then
        mv "$part" "$out"
        printf '%s\n' "$line" >> "$INV.new"
        echo "ok CA $line"
        fetched=$((fetched + 1)); zip_bytes=$((zip_bytes + size))
        [ "$(cut -f6 <<<"$line")" = "0" ] && zero_rows=$((zero_rows + 1))
        ok=1; break
      fi
      echo "reject CA survey=$survey year=$year quarter=$quarter try=$try: zip failed validation"
    else
      body=""; [ "$size" -le 64 ] && [ -f "$part" ] && body="$(tr -c '[:print:]' '?' < "$part")"
      echo "reject CA survey=$survey year=$year quarter=$quarter try=$try http=$code bytes=$size body='$body'"
    fi
    rm -f "$part"
    sleep $((try * 10))
  done
  if [ "$ok" != 1 ]; then
    echo "FAILED CA survey=$survey year=$year quarter=$quarter after $MAX_TRIES tries"
    failed=$((failed + 1))
  fi
done < "$PINS"

mv "$INV.new" "$INV"
cp "$INV" "$LOG_DIR/inventory.$RUN_TS.tsv"
echo "[$(date -Is)] summary pinned=$n fetched=$fetched cached=$cached empty_204=$empty" \
  "header_only_zips=$zero_rows zip_bytes=$zip_bytes failed=$failed"
if [ "$failed" -gt 0 ]; then
  echo "FATAL: $failed downloads failed; re-run download.sh to resume" >&2
  exit 1
fi
# Early survey years legitimately lack CA rows (age data were uploaded later
# or not at all), but a majority-empty run means DATRAS is degraded.
if [ $(( (empty + zero_rows) * 2 )) -gt "$n" ]; then
  echo "FATAL: $((empty + zero_rows)) of $n pinned quarters returned no CA rows (more than 50%); DATRAS may be degraded" >&2
  exit 1
fi
echo "[$(date -Is)] download done dataset=$DATASET_ID"
