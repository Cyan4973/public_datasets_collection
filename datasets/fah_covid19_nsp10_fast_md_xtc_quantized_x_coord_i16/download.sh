#!/usr/bin/env bash
# Download the 60 pinned Folding@home SARS-CoV-2 nsp10 FAST trajectories (XTC)
# from the public AWS Open Data bucket fah-public-data-covid19-cryptic-pockets.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) ;; *) DATA_DIR="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="fah_covid19_nsp10_fast_md_xtc_quantized_x_coord_i16"
DOWNLOAD_DIR="$DATA_DIR/downloads/$DATASET_ID"
LOG_DIR="$DATA_DIR/logs/$DATASET_ID"
BUCKET_URL="https://fah-public-data-covid19-cryptic-pockets.s3.us-east-2.amazonaws.com"
PREFIX="SARS-CoV-2/nsp10/FAST_simulations/"
SOURCES="$RECIPE_DIR/sources.tsv"
TOOL="$RECIPE_DIR/scripts/fah_xtc.py"

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

# 1. Anonymous ListObjectsV2: every pinned key must still exist with its size and ETag.
listing="$DOWNLOAD_DIR/listing.xml"
rm -f "$listing.part"
curl --fail --silent --show-error --location --retry 5 --retry-delay 3 --max-time 120 \
  --output "$listing.part" "$BUCKET_URL/?list-type=2&prefix=$PREFIX"
mv "$listing.part" "$listing"
python3 -I "$TOOL" validate-listing "$listing" "$SOURCES"

# 2. Fetch each trajectory (resumable, stall-bounded), then validate size, S3
#    multipart ETag, XTC header (magic 1995, 1866 atoms, precision 1000) and the
#    final frame (step 10,000,000 = 40 ns, ending exactly at EOF).
checks="$DOWNLOAD_DIR/sha256.tsv"
: > "$checks.part"
count=0
tail -n +2 "$SOURCES" | while IFS=$'\t' read -r key size etag _modified; do
  [ -n "$key" ] || continue
  name="${key##*/}"
  out="$DOWNLOAD_DIR/$name"
  if [ -f "$out" ] && [ "$(stat -c %s "$out")" = "$size" ]; then
    echo "cache_hit $name"
  else
    rm -f "$out"
    part="$out.part"
    if [ ! -f "$part" ] || [ "$(stat -c %s "$part")" -lt "$size" ]; then
      curl --fail --location --silent --show-error -C - \
        --retry 10 --retry-delay 5 --retry-all-errors \
        --speed-limit 1024 --speed-time 120 \
        --output "$part" "$BUCKET_URL/$key"
    fi
    if [ "$(stat -c %s "$part")" != "$size" ]; then
      echo "FATAL: $name has $(stat -c %s "$part") bytes, expected $size" >&2
      rm -f "$part"
      exit 1
    fi
    mv "$part" "$out"
  fi
  if ! line="$(python3 -I "$TOOL" validate-download "$out" "$size" "$etag")"; then
    echo "FATAL: $name failed validation; removing it" >&2
    rm -f "$out"
    exit 1
  fi
  echo "$line"
  sha="${line##*sha256=}"
  printf '%s\t%s\t%s\n' "$name" "$size" "$sha" >> "$checks.part"
  count=$((count + 1))
done
mv "$checks.part" "$checks"
n="$(wc -l < "$checks" | tr -d ' ')"
if [ "$n" != "60" ]; then
  echo "FATAL: validated $n trajectories, expected 60" >&2
  exit 1
fi
echo "[$(date -Is)] download done dataset=$DATASET_ID files=$n bytes=$(awk -F'\t' '{s+=$2} END {print s}' "$checks")"
