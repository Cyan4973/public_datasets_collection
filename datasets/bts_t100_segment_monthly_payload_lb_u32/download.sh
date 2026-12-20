#!/usr/bin/env bash
# Fetch one zip per data year (1990..2025) of the BTS TranStats T-100 Segment
# (All Carriers) table through the public DL_SelectFields.aspx form postback,
# requesting only the PAYLOAD column plus the record keys. Each year uses a
# fresh cookie jar and freshly extracted __VIEWSTATE / __VIEWSTATEGENERATOR /
# __EVENTVALIDATION. Responses must be application/zip and pass
# scripts/validate_year.py; the canonical (order-independent) sha256 of each
# year is compared with the pin in resources.tsv when one is recorded.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="bts_t100_segment_monthly_payload_lb_u32"
FORM_URL="https://www.transtats.bts.gov/DL_SelectFields.aspx?gnoyr_VQ=FMG&QO_fu146_anzr=Nv4%20Pn44vr45"
FIELDS=(YEAR MONTH UNIQUE_CARRIER ORIGIN DEST AIRCRAFT_TYPE AIRCRAFT_CONFIG CLASS DATA_SOURCE PAYLOAD)
FIRST_YEAR=1990
LAST_YEAR=2025
MAX_ATTEMPTS=6
PAUSE_SECONDS=5
UA="openzl-public-datasets-bts-t100/1.0"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
WORK_DIR="$DOWNLOAD_DIR/.work"

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR" "$WORK_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID years=$FIRST_YEAR..$LAST_YEAR"

pin_for() {
  awk -F'\t' -v y="$1" '$1 == y { print $2 }' "$RECIPE_DIR/resources.tsv"
}

ledger="$DOWNLOAD_DIR/canonical_sha256.tsv"
printf 'year\trows\tus_rows\tcanonical_sha256\tzip_bytes\n' > "$ledger.part"
total=0
count=0
for year in $(seq "$FIRST_YEAR" "$LAST_YEAR"); do
  out="$DOWNLOAD_DIR/T100_SEGMENT_ALL_CARRIER_${year}.zip"
  line=""
  if [ -s "$out" ] && line="$(python3 -I "$RECIPE_DIR/scripts/validate_year.py" "$out" "$year")"; then
    echo "cache_hit year=$year"
  else
    rm -f "$out"
    line=""
    for attempt in $(seq 1 "$MAX_ATTEMPTS"); do
      [ "$attempt" -gt 1 ] && sleep $((attempt * 20))
      rm -f "$WORK_DIR/jar.txt" "$WORK_DIR/form.html" "$WORK_DIR/post.curlrc" "$out.part"
      if ! curl --fail --silent --show-error --location --max-time 180 \
          --retry 5 --retry-delay 10 --retry-all-errors --user-agent "$UA" \
          --cookie-jar "$WORK_DIR/jar.txt" --output "$WORK_DIR/form.html" "$FORM_URL"; then
        echo "warn year=$year attempt=$attempt form GET failed"; continue
      fi
      if ! python3 -I "$RECIPE_DIR/scripts/form_fields.py" "$WORK_DIR/form.html" "$year" "${FIELDS[@]}" \
          > "$WORK_DIR/post.curlrc"; then
        echo "warn year=$year attempt=$attempt form page did not have the expected fields"; continue
      fi
      sleep 2
      echo "post year=$year attempt=$attempt"
      if ! ctype="$(curl --fail --silent --show-error --location \
          --speed-limit 1024 --speed-time 180 --user-agent "$UA" \
          --cookie "$WORK_DIR/jar.txt" --cookie-jar "$WORK_DIR/jar.txt" \
          --referer "$FORM_URL" --config "$WORK_DIR/post.curlrc" \
          --output "$out.part" --write-out '%{content_type}' "$FORM_URL")"; then
        echo "warn year=$year attempt=$attempt POST failed"; continue
      fi
      case "$ctype" in
        application/zip*|application/x-zip*) ;;
        *) echo "warn year=$year attempt=$attempt content_type=$ctype (not a zip; likely an HTML error page)"; continue ;;
      esac
      if line="$(python3 -I "$RECIPE_DIR/scripts/validate_year.py" "$out.part" "$year")"; then
        mv "$out.part" "$out"
        break
      fi
      echo "warn year=$year attempt=$attempt semantic validation failed"
      mv "$out.part" "$out.bad" || true
      line=""
    done
    if [ -z "$line" ]; then
      echo "FATAL: year=$year not obtained after $MAX_ATTEMPTS attempts" >&2
      exit 1
    fi
    sleep "$PAUSE_SECONDS"
  fi
  got_sha="$(printf '%s\n' "$line" | cut -f4)"
  pin="$(pin_for "$year")"
  if [ -n "$pin" ] && [ "$pin" != "-" ] && [ "$pin" != "$got_sha" ]; then
    if [ "${T100_ALLOW_REVISION:-0}" = "1" ]; then
      echo "warn year=$year canonical sha256 differs from pin (upstream revision accepted by T100_ALLOW_REVISION=1): pin=$pin got=$got_sha"
    else
      echo "FATAL: year=$year canonical sha256 mismatch pin=$pin got=$got_sha (upstream revision? rerun with T100_ALLOW_REVISION=1 to accept)" >&2
      mv "$out" "$out.revised"
      exit 1
    fi
  fi
  bytes="$(wc -c < "$out" | tr -d ' ')"
  printf '%s\t%s\n' "$line" "$bytes" >> "$ledger.part"
  echo "ok year=$year $(printf '%s' "$line" | cut -f2,3 | tr '\t' ' ') zip_bytes=$bytes canonical_sha256=$got_sha pinned=${pin:--}"
  total=$((total + bytes))
  count=$((count + 1))
done

expected=$((LAST_YEAR - FIRST_YEAR + 1))
if [ "$count" != "$expected" ]; then
  echo "FATAL: expected $expected years, validated $count" >&2
  exit 1
fi
mv "$ledger.part" "$ledger"
rm -rf "$WORK_DIR"
echo "validated_years=$count total_zip_bytes=$total"
echo "[$(date -Is)] download done dataset=$DATASET_ID"
