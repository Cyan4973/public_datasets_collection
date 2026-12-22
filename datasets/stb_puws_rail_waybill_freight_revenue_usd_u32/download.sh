#!/usr/bin/env bash
# Fetch the 29 annual STB Public Use Waybill Sample zips (1996-2024) listed in
# resources.tsv from https://www.stb.gov/wp-content/uploads/ . Each zip is
# fetched resumably into <name>.part, size-checked against the pin, then
# semantically validated by scripts/validate_zip.py (pinned record member
# name/size/CRC32, every record 247 bytes, revenue field grammar, record count)
# before being renamed into place. A sha256 ledger of the accepted zips is
# written to downloads/<id>/zip_sha256.tsv.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="stb_puws_rail_waybill_freight_revenue_usd_u32"
BASE_URL="https://www.stb.gov/wp-content/uploads"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

ledger="$DOWNLOAD_DIR/zip_sha256.tsv"
printf 'year\tzip_name\tzip_bytes\tsha256\trecords\tvalues\tblank_dropped\tmalformed_dropped\tzero_kept\tmin\tmax\n' > "$ledger.part"
count=0
total=0
while IFS=$'\t' read -r year zip_name zip_bytes member member_bytes member_crc expected_records; do
  [ "$year" = "year" ] && continue
  out="$DOWNLOAD_DIR/$zip_name"
  url="$BASE_URL/$zip_name"
  if [ -f "$out" ] && [ "$(wc -c < "$out" | tr -d ' ')" = "$zip_bytes" ]; then
    echo "cached year=$year $zip_name"
  else
    rm -f "$out"
    ok=0
    for attempt in 1 2 3 4 5; do
      if [ -f "$out.part" ]; then
        have="$(wc -c < "$out.part" | tr -d ' ')"
        if [ "$have" -gt "$zip_bytes" ]; then
          echo "warn year=$year partial larger than pin ($have > $zip_bytes); restarting"
          rm -f "$out.part"
        fi
      fi
      if [ -f "$out.part" ] && [ "$(wc -c < "$out.part" | tr -d ' ')" = "$zip_bytes" ]; then
        ok=1
        break
      fi
      echo "fetch year=$year attempt=$attempt url=$url"
      if curl -fL -C - --retry 10 --retry-delay 5 --retry-all-errors \
          --speed-limit 1024 --speed-time 120 -sS -o "$out.part" "$url" < /dev/null; then
        have="$(wc -c < "$out.part" | tr -d ' ')"
        if [ "$have" = "$zip_bytes" ]; then
          ok=1
          break
        fi
        echo "warn year=$year got $have bytes, expected $zip_bytes"
        if [ "$have" -gt "$zip_bytes" ]; then rm -f "$out.part"; fi
      else
        echo "warn year=$year curl failed (attempt $attempt); will resume"
      fi
      sleep $((attempt * 10))
    done
    if [ "$ok" != 1 ]; then
      echo "FATAL: year=$year could not fetch $url with pinned size $zip_bytes" >&2
      exit 1
    fi
    head4="$(head -c 4 "$out.part" | od -An -tx1 | tr -d ' \n')"
    if [ "$head4" != "504b0304" ]; then
      echo "FATAL: year=$year payload is not a zip (magic $head4)" >&2
      mv "$out.part" "$out.bad"
      exit 1
    fi
    mv "$out.part" "$out"
  fi
  if ! line="$(python3 -I "$RECIPE_DIR/scripts/validate_zip.py" "$RECIPE_DIR" "$out" "$year" < /dev/null)"; then
    echo "FATAL: year=$year semantic validation failed for $out" >&2
    mv "$out" "$out.bad"
    exit 1
  fi
  sha="$(sha256sum "$out" | cut -d' ' -f1)"
  stats="$(printf '%s' "$line" | cut -f2-)"
  printf '%s\t%s\t%s\t%s\t%s\n' "$year" "$zip_name" "$zip_bytes" "$sha" "$stats" >> "$ledger.part"
  echo "ok year=$year zip=$zip_name bytes=$zip_bytes sha256=$sha stats=$(printf '%s' "$stats" | tr '\t' ' ')"
  count=$((count + 1))
  total=$((total + zip_bytes))
done < "$RECIPE_DIR/resources.tsv"

if [ "$count" != 29 ]; then
  echo "FATAL: expected 29 years, validated $count" >&2
  exit 1
fi
mv "$ledger.part" "$ledger"
echo "validated_years=$count total_zip_bytes=$total"
echo "[$(date -Is)] download done dataset=$DATASET_ID"
