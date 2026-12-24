#!/usr/bin/env bash
# Fetch the 26 BTS TranStats PREZIP files
#   https://transtats.bts.gov/PREZIP/Origin_and_Destination_Survey_DB1BMarket_<YYYY>_1.zip
# (DB1B Market table, first quarter, 2000..2025). Each zip holds one deflate
# CSV member (~1.0-1.9 GB inflated) plus readme.html; it is NEVER extracted to
# disk. Content-Length, member CRC-32 and member sizes are pinned in
# resources.tsv. download.sh refuses an upstream revision (HEAD Content-Length
# differs from the pin; re-pin resources.tsv to accept one), resumes partial files
# with curl -C -, and accepts a file only after scripts/validate_zip.py has
# inflated the whole CSV member (CRC check) and checked header/Year/Quarter/
# MktFare format. A sha256 ledger is written to downloads/<id>/sha256.tsv.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="bts_db1b_market_fare_cents_u32"
BASE_URL="https://transtats.bts.gov/PREZIP"
UA="openzl-public-datasets-bts-db1b/1.0"
MAX_ATTEMPTS=8
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

ledger="$DOWNLOAD_DIR/sha256.tsv"
printf 'year\tdata_rows\tsha256\tzip_bytes\n' > "$ledger.part"
count=0
total=0
while IFS=$'\t' read -r year clen crc cs us _lm; do
  [ "$year" = "year" ] && continue
  name="Origin_and_Destination_Survey_DB1BMarket_${year}_1.zip"
  url="$BASE_URL/$name"
  out="$DOWNLOAD_DIR/$name"
  line=""

  if [ -s "$out" ]; then
    if line="$(python3 -I "$RECIPE_DIR/scripts/validate_zip.py" "$out" "$year" "$clen" "$crc" "$cs" "$us")"; then
      echo "cache_hit year=$year"
    else
      echo "warn year=$year cached file failed validation; refetching"
      mv "$out" "$out.bad"
      line=""
    fi
  fi

  if [ -z "$line" ]; then
    # Current upstream size must equal the pin (BTS occasionally republishes files).
    head_len="$(curl -sS -fIL --max-time 60 --retry 5 --retry-delay 5 --user-agent "$UA" "$url" < /dev/null \
      | tr -d '\r' | awk 'BEGIN{IGNORECASE=1} /^content-length:/{v=$2} END{print v}')"
    if [ "$head_len" != "$clen" ]; then
      echo "FATAL: year=$year upstream Content-Length '$head_len' != pin $clen (upstream revision or outage; a revision needs new resources.tsv pins)" >&2
      exit 1
    fi
    for attempt in $(seq 1 "$MAX_ATTEMPTS"); do
      have=0
      [ -f "$out.part" ] && have="$(wc -c < "$out.part" | tr -d ' ')"
      if [ "$have" -gt "$clen" ]; then
        echo "warn year=$year .part larger than pin; restarting"; rm -f "$out.part"; have=0
      fi
      if [ "$have" -lt "$clen" ]; then
        echo "fetch year=$year attempt=$attempt resume_from=$have of $clen"
        curl -fL -C - --retry 10 --retry-delay 5 --retry-all-errors \
          --speed-limit 1024 --speed-time 120 --user-agent "$UA" \
          --silent --show-error --output "$out.part" "$url" < /dev/null \
          || { echo "warn year=$year attempt=$attempt curl exit $?"; sleep $((attempt * 10)); continue; }
      fi
      if line="$(python3 -I "$RECIPE_DIR/scripts/validate_zip.py" "$out.part" "$year" "$clen" "$crc" "$cs" "$us")"; then
        mv "$out.part" "$out"
        break
      fi
      echo "warn year=$year attempt=$attempt semantic validation failed; discarding partial"
      mv "$out.part" "$out.bad"
      line=""
    done
    if [ -z "$line" ]; then
      echo "FATAL: year=$year not obtained after $MAX_ATTEMPTS attempts" >&2
      exit 1
    fi
  fi
  rm -f "$out.bad"
  printf '%s\n' "$line" >> "$ledger.part"
  bytes="$(printf '%s' "$line" | cut -f4)"
  echo "ok year=$year data_rows=$(printf '%s' "$line" | cut -f2) zip_bytes=$bytes sha256=$(printf '%s' "$line" | cut -f3)"
  total=$((total + bytes))
  count=$((count + 1))
done < "$RECIPE_DIR/resources.tsv"

if [ "$count" != 26 ]; then
  echo "FATAL: expected 26 files, validated $count" >&2
  exit 1
fi
mv "$ledger.part" "$ledger"
echo "validated_files=$count total_zip_bytes=$total"
echo "[$(date -Is)] download done dataset=$DATASET_ID"
