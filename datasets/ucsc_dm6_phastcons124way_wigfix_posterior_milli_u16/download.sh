#!/usr/bin/env bash
# Download the 7 pinned main-chromosome dm6 phastCons124way wigFix.gz files
# (size + upstream MD5), the md5sum.txt (SHA-256 pinned) and the license
# documents, then strictly parse every file.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="ucsc_dm6_phastcons124way_wigfix_posterior_milli_u16"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
UA="openzl-public-datasets-ucsc-dm6-phastcons124way/1.0"

BASE="https://hgdownload.soe.ucsc.edu/goldenPath/dm6/phastCons124way"
WIG_BASE="$BASE/dm6.124way.phastCons"
README_URL="$BASE/README.txt"
MD5_URL="$WIG_BASE/md5sum.txt"
CONDITIONS_URL="https://genome.ucsc.edu/conditions.html"
MD5_LIST_SHA256="39306db8ff2a756e949e19852b38db49d1488689b3950354f50b43c77328d050"
TOTAL_BYTES=124162936

# chrom size md5
FILES="chr2L 22096471 6f911a3a245f91f7c4b2ed020831c382
chr2R 22225648 8ed131320fab5c644cb10cf257218424
chr3L 24987773 9d9bde39600261d7bc33eafaed58066f
chr3R 28777304 bb79c9152704245f58e6c19f09649743
chr4 1337207 96b51e38425767c49aa416f6a8b4e6d2
chrX 22751147 c95a243afe22468cb8f7db8010a84578
chrY 1987386 231b27dc95473e4c8f445b7e71d1f97b"

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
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

require_phrase() {
  local path="$1" phrase="$2"
  if ! tr -s ' \t\r\n' ' ' < "$path" | grep -qiF "$phrase"; then
    echo "FATAL: $path lacks expected text: $phrase" >&2
    exit 1
  fi
}

# --- license documents and checksum list -------------------------------------
fetch_small "$README_URL" "$DOWNLOAD_DIR/README.txt"
fetch_small "$CONDITIONS_URL" "$DOWNLOAD_DIR/ucsc_conditions.html"
require_phrase "$DOWNLOAD_DIR/README.txt" "All the files in this directory are freely available for public use."
require_phrase "$DOWNLOAD_DIR/README.txt" "phastCons scores"
require_phrase "$DOWNLOAD_DIR/README.txt" "D. melanogaster/dm6"
require_phrase "$DOWNLOAD_DIR/ucsc_conditions.html" "freely available for any use"
sha256sum "$DOWNLOAD_DIR/README.txt" "$DOWNLOAD_DIR/ucsc_conditions.html"
echo "license_text_ok=1"

fetch_small "$MD5_URL" "$DOWNLOAD_DIR/md5sum.txt"
printf '%s  %s\n' "$MD5_LIST_SHA256" "$DOWNLOAD_DIR/md5sum.txt" | sha256sum --check --status || {
  echo "FATAL: md5sum.txt SHA-256 mismatch (got $(sha256sum "$DOWNLOAD_DIR/md5sum.txt" | cut -d' ' -f1))" >&2
  exit 1
}

# --- wigFix files (resumable) -------------------------------------------------
total=0
while read -r chrom size md5; do
  name="$chrom.phastCons124way.wigFix.gz"
  out="$DOWNLOAD_DIR/$name"
  listed="$(awk -v n="$name" '$2==n {print $1}' "$DOWNLOAD_DIR/md5sum.txt")"
  [ "$listed" = "$md5" ] || { echo "FATAL: md5sum.txt entry for $name is '$listed', pinned $md5" >&2; exit 1; }
  if [ "${FORCE_DOWNLOAD:-0}" = "1" ]; then rm -f "$out" "$out.part"; fi
  if [ -s "$out" ] && [ "$(wc -c < "$out" | tr -d ' ')" = "$size" ]; then
    echo "cache_hit $out"
  else
    rm -f "$out"
    if [ -s "$out.part" ] && [ "$(wc -c < "$out.part" | tr -d ' ')" -gt "$size" ]; then
      rm -f "$out.part"
    fi
    curl --fail --location --continue-at - \
      --retry 10 --retry-delay 5 --retry-all-errors \
      --speed-limit 1024 --speed-time 120 \
      --user-agent "$UA" --output "$out.part" "$WIG_BASE/$name"
    mv "$out.part" "$out"
  fi
  actual="$(wc -c < "$out" | tr -d ' ')"
  [ "$actual" = "$size" ] || { echo "FATAL: $name size $actual != $size" >&2; exit 1; }
  got="$(md5sum "$out" | cut -d' ' -f1)"
  [ "$got" = "$md5" ] || { echo "FATAL: $name md5 $got != $md5" >&2; exit 1; }
  gzip -t "$out"
  echo "file_ok $name bytes=$actual md5=$md5 sha256=$(sha256sum "$out" | cut -d' ' -f1)"
  total=$((total + actual))
done <<< "$FILES"
echo "wigfix_bytes_total=$total"
[ "$total" = "$TOTAL_BYTES" ] || { echo "FATAL: total $total != $TOTAL_BYTES" >&2; exit 1; }

# --- semantic validation: strict parse of every header and value --------------
python3 -I "$RECIPE_DIR/scripts/wigfix_phastcons.py" selftest
python3 -I "$RECIPE_DIR/scripts/wigfix_phastcons.py" validate \
  --downloads "$DOWNLOAD_DIR" --stats "$DOWNLOAD_DIR/validation.json"

echo "[$(date -Is)] download done dataset=$DATASET_ID"
