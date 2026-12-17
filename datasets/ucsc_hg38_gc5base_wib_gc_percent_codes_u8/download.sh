#!/usr/bin/env bash
# Download the pinned hg38 gc5Base wiggle table (hg38.gc5Base.wig.gz) and the
# 24 per-chromosome byte ranges (chr1-22, X, Y) of the UCSC wiggle-binary file
# hg38.gc5Base.wib. The 31.7 MB of alt/random/chrUn/fix/chrM blocks in the
# 619 MB .wib are never fetched.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="ucsc_hg38_gc5base_wib_gc_percent_codes_u8"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
WIB_DIR="$DOWNLOAD_DIR/wib"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
UA="openzl-public-datasets-ucsc-gc5base/1.0"

BASE="https://hgdownload.soe.ucsc.edu/goldenPath/hg38/bigZips"
TABLE_URL="$BASE/hg38.gc5Base.wig.gz"
WIB_URL="$BASE/hg38.gc5Base.wib"
README_URL="$BASE/README.txt"
DB_README_URL="https://hgdownload.soe.ucsc.edu/goldenPath/hg38/database/README.txt"
CONDITIONS_URL="https://genome.ucsc.edu/conditions.html"

TABLE_BYTES=11686372
TABLE_SHA256="63c945a68de779d7b6d621b63fb39c1f4030d2d008f2e4ec4f4739f8c9315412"
WIB_TOTAL_BYTES=619235481
RANGE_TOTAL=587556191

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

check_size() {
  local expected="$1" path="$2" actual
  actual="$(wc -c < "$path" | tr -d ' ')"
  [ "$actual" = "$expected" ] || { echo "FATAL: $path is $actual bytes, expected $expected" >&2; exit 1; }
}

require_phrase() {
  local path="$1" phrase="$2"
  if ! tr -s ' \t\r\n' ' ' < "$path" | grep -qiF "$phrase"; then
    echo "FATAL: $path lacks expected text: $phrase" >&2
    exit 1
  fi
}

# --- documentation and license text ------------------------------------------
fetch_small "$README_URL" "$DOWNLOAD_DIR/README_bigZips.txt"
fetch_small "$DB_README_URL" "$DOWNLOAD_DIR/README_database.txt"
fetch_small "$CONDITIONS_URL" "$DOWNLOAD_DIR/ucsc_conditions.html"
require_phrase "$DOWNLOAD_DIR/README_bigZips.txt" "hg38.gc5Base.wigVarStep.gz - ascii data wiggle variable step values used"
require_phrase "$DOWNLOAD_DIR/README_bigZips.txt" "they do include patch sequences"
require_phrase "$DOWNLOAD_DIR/README_bigZips.txt" "NCBI places no restrictions on the use or distribution of the GenBank data"
require_phrase "$DOWNLOAD_DIR/README_database.txt" "All the files and tables in this directory are freely usable for any purpose."
require_phrase "$DOWNLOAD_DIR/ucsc_conditions.html" "The sequence and annotation data displayed in the Genome Browser are freely available for any use"
sha256sum "$DOWNLOAD_DIR"/README_bigZips.txt "$DOWNLOAD_DIR"/README_database.txt "$DOWNLOAD_DIR"/ucsc_conditions.html
echo "license_text_ok=1"

# --- wiggle table (11.7 MB, pinned) ------------------------------------------
table="$DOWNLOAD_DIR/hg38.gc5Base.wig.gz"
if [ -s "$table" ] && [ "$(wc -c < "$table" | tr -d ' ')" = "$TABLE_BYTES" ] && [ "${FORCE_DOWNLOAD:-0}" != "1" ]; then
  echo "cache_hit $table"
else
  [ "${FORCE_DOWNLOAD:-0}" = "1" ] && rm -f "$table.part"
  rm -f "$table"
  curl --fail --location --continue-at - \
    --retry 10 --retry-delay 5 --retry-all-errors \
    --speed-limit 1024 --speed-time 120 \
    --user-agent "$UA" --output "$table.part" "$TABLE_URL"
  mv "$table.part" "$table"
fi
check_size "$TABLE_BYTES" "$table"
check_sha256 "$TABLE_SHA256" "$table"
gzip -t "$table"
echo "table_ok bytes=$TABLE_BYTES sha256=$TABLE_SHA256"

# --- .wib identity -------------------------------------------------------------
remote_len="$(curl --fail --silent --show-error --location --head --max-time 120 \
  --retry 5 --retry-delay 3 --retry-all-errors --user-agent "$UA" "$WIB_URL" \
  | tr -d '\r' | awk 'tolower($1)=="content-length:" {v=$2} END {print v}')"
if [ "$remote_len" != "$WIB_TOTAL_BYTES" ]; then
  echo "FATAL: remote hg38.gc5Base.wib length '$remote_len' != pinned $WIB_TOTAL_BYTES" >&2
  exit 1
fi
echo "wib_identity_ok content_length=$remote_len"

# --- byte-range plan from the table (asserts tiling, contiguity, pinned offsets)
python3 -I "$RECIPE_DIR/scripts/gc5base_wib.py" plan --table "$table" --out "$DOWNLOAD_DIR/wib_range_plan.txt"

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
  [ "${FORCE_DOWNLOAD:-0}" = "1" ] && rm -f "$part"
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
[ "$total" = "$RANGE_TOTAL" ] || { echo "FATAL: range total $total != pinned $RANGE_TOTAL" >&2; exit 1; }

# --- semantic validation of every wiggle block --------------------------------
python3 -I "$RECIPE_DIR/scripts/gc5base_wib.py" validate --table "$table" --wib-dir "$WIB_DIR" \
  --out "$DOWNLOAD_DIR/wib_validation.json"

echo "[$(date -Is)] download done dataset=$DATASET_ID"
