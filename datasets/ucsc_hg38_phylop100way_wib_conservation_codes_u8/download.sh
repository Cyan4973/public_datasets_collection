#!/usr/bin/env bash
# Download the pinned hg38 phyloP100way wiggle table and the per-chromosome
# byte ranges (chr17-chr22) of the UCSC wiggle-binary file phyloP100way.wib.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="ucsc_hg38_phylop100way_wib_conservation_codes_u8"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
WIB_DIR="$DOWNLOAD_DIR/wib"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
UA="openzl-public-datasets-ucsc-phylop100way/1.0"

HOST="https://hgdownload.soe.ucsc.edu"
TABLE_URL="$HOST/goldenPath/hg38/database/phyloP100way.txt.gz"
SQL_URL="$HOST/goldenPath/hg38/database/phyloP100way.sql"
DB_README_URL="$HOST/goldenPath/hg38/database/README.txt"
PHYLOP_README_URL="$HOST/goldenPath/hg38/phyloP100way/README.txt"
CONDITIONS_URL="https://genome.ucsc.edu/conditions.html"
WIB_URL="$HOST/gbdb/hg38/multiz100way/phyloP100way.wib"

TABLE_BYTES=90318931
TABLE_SHA256="a685fe2b7f2470e3e8cf7357682a8f34a6b0d7b7048b5acefc57b8d22c4bf650"
SQL_SHA256="c6743e34716512cccdbf0c594b435393bb2a34f53148f03d6a31b8d61ae85f3d"
WIB_TOTAL_BYTES=2944991967

mkdir -p "$DOWNLOAD_DIR" "$WIB_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

fetch_small() {
  local url="$1" out="$2"
  if [ -s "$out" ] && [ "${FORCE_DOWNLOAD:-0}" != "1" ]; then
    echo "cache_hit $out"
    return
  fi
  rm -f "$out.part"
  curl --fail --silent --show-error --location \
    --retry 5 --retry-delay 3 --retry-all-errors \
    --max-time 300 --max-filesize 2000000 \
    --user-agent "$UA" --output "$out.part" "$url"
  mv "$out.part" "$out"
}

check_sha256() {
  local expected="$1" path="$2"
  printf '%s  %s\n' "$expected" "$path" | sha256sum --check --status || {
    echo "FATAL: SHA-256 mismatch for $path (got $(sha256sum "$path" | cut -d' ' -f1))" >&2
    exit 1
  }
}

require_phrase() {
  local path="$1" phrase="$2"
  if ! tr -s ' \t\r\n' ' ' < "$path" | grep -qiF "$phrase"; then
    echo "FATAL: $path lacks expected text: $phrase" >&2
    exit 1
  fi
}

# --- metadata, schema, license documents -----------------------------------
fetch_small "$SQL_URL" "$DOWNLOAD_DIR/phyloP100way.sql"
check_sha256 "$SQL_SHA256" "$DOWNLOAD_DIR/phyloP100way.sql"
fetch_small "$DB_README_URL" "$DOWNLOAD_DIR/README_database.txt"
fetch_small "$PHYLOP_README_URL" "$DOWNLOAD_DIR/README_phyloP100way.txt"
fetch_small "$CONDITIONS_URL" "$DOWNLOAD_DIR/ucsc_conditions.html"
require_phrase "$DOWNLOAD_DIR/README_database.txt" "All the files and tables in this directory are freely usable for any purpose."
require_phrase "$DOWNLOAD_DIR/README_phyloP100way.txt" "All the files in this directory are freely available for public use."
require_phrase "$DOWNLOAD_DIR/README_phyloP100way.txt" "phyloP"
require_phrase "$DOWNLOAD_DIR/ucsc_conditions.html" "freely available for any use"
sha256sum "$DOWNLOAD_DIR"/README_database.txt "$DOWNLOAD_DIR"/README_phyloP100way.txt "$DOWNLOAD_DIR"/ucsc_conditions.html
echo "license_text_ok=1"

# --- wiggle table (90 MB, pinned) -------------------------------------------
table="$DOWNLOAD_DIR/phyloP100way.txt.gz"
if [ -s "$table" ] && [ "$(wc -c < "$table" | tr -d ' ')" = "$TABLE_BYTES" ] && [ "${FORCE_DOWNLOAD:-0}" != "1" ]; then
  echo "cache_hit $table"
else
  [ "${FORCE_DOWNLOAD:-0}" = "1" ] && rm -f "$table" "$table.part"
  curl --fail --location --continue-at - \
    --retry 10 --retry-delay 5 --retry-all-errors \
    --speed-limit 1024 --speed-time 120 \
    --user-agent "$UA" --output "$table.part" "$TABLE_URL"
  mv "$table.part" "$table"
fi
actual="$(wc -c < "$table" | tr -d ' ')"
[ "$actual" = "$TABLE_BYTES" ] || { echo "FATAL: table size $actual != $TABLE_BYTES" >&2; exit 1; }
check_sha256 "$TABLE_SHA256" "$table"
gzip -t "$table"
echo "table_ok bytes=$actual sha256=$TABLE_SHA256"

# --- .wib identity ------------------------------------------------------------
remote_len="$(curl --fail --silent --show-error --location --head --max-time 120 \
  --retry 5 --retry-delay 3 --retry-all-errors --user-agent "$UA" "$WIB_URL" \
  | tr -d '\r' | awk 'tolower($1)=="content-length:" {v=$2} END {print v}')"
if [ "$remote_len" != "$WIB_TOTAL_BYTES" ]; then
  echo "FATAL: remote phyloP100way.wib length '$remote_len' != pinned $WIB_TOTAL_BYTES" >&2
  exit 1
fi
echo "wib_identity_ok content_length=$remote_len"

# --- byte-range plan from the table (asserts contiguity + pinned offsets) ----
python3 "$RECIPE_DIR/scripts/phylop_wib.py" plan --table "$table" --out "$DOWNLOAD_DIR/wib_range_plan.txt"

# Fetch one inclusive byte range with manual resume (curl -C - does not
# combine with -r). Each attempt asks for the missing tail only; a server
# that ignores the Range header is rejected by the 206 check and by
# --max-filesize (a full-file 200 response would exceed it).
fetch_range() {
  local chrom="$1" start="$2" length="$3"
  local out="$WIB_DIR/$chrom.wib.bin" part="$WIB_DIR/$chrom.wib.bin.part" piece="$WIB_DIR/$chrom.wib.bin.piece"
  local end=$((start + length - 1))
  if [ -s "$out" ] && [ "$(wc -c < "$out" | tr -d ' ')" = "$length" ] && [ "${FORCE_DOWNLOAD:-0}" != "1" ]; then
    echo "cache_hit $out"
    return
  fi
  [ "${FORCE_DOWNLOAD:-0}" = "1" ] && rm -f "$out" "$part"
  rm -f "$out"
  touch "$part"
  local attempt=0 have code rc
  while :; do
    have="$(wc -c < "$part" | tr -d ' ')"
    if [ "$have" -eq "$length" ]; then break; fi
    if [ "$have" -gt "$length" ]; then
      echo "FATAL: $part grew past expected length ($have > $length)" >&2
      exit 1
    fi
    attempt=$((attempt + 1))
    if [ "$attempt" -gt 40 ]; then
      echo "FATAL: $chrom range incomplete after 40 attempts ($have/$length)" >&2
      exit 1
    fi
    rm -f "$piece"
    rc=0
    code="$(curl --silent --show-error --location \
      --speed-limit 1024 --speed-time 120 \
      --max-filesize $((length - have)) \
      --range "$((start + have))-$end" \
      --user-agent "$UA" --output "$piece" --write-out '%{http_code}' "$WIB_URL")" || rc=$?
    if [ "$code" != "206" ]; then
      echo "WARN: $chrom attempt $attempt http=$code rc=$rc; retrying" >&2
      rm -f "$piece"
      sleep 5
      continue
    fi
    if [ -s "$piece" ]; then
      cat "$piece" >> "$part"
    fi
    rm -f "$piece"
    if [ "$rc" != "0" ]; then
      echo "WARN: $chrom attempt $attempt curl rc=$rc after partial transfer; resuming" >&2
      sleep 5
    fi
  done
  mv "$part" "$out"
  echo "range_ok $chrom start=$start length=$length"
}

total=0
while read -r chrom start length rows; do
  fetch_range "$chrom" "$start" "$length"
  total=$((total + length))
done < "$DOWNLOAD_DIR/wib_range_plan.txt"
echo "wib_range_bytes_total=$total"

# --- semantic validation of every wiggle block -------------------------------
python3 "$RECIPE_DIR/scripts/phylop_wib.py" validate --table "$table" --wib-dir "$WIB_DIR" \
  --out "$DOWNLOAD_DIR/wib_validation.json"

echo "[$(date -Is)] download done dataset=$DATASET_ID"
