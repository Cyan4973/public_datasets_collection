#!/usr/bin/env bash
# Fetch the 30 pinned Silixa iDAS TDMS files listed in sources.tsv from the
# public GDR data lake (anonymous S3 HTTPS). Each file is resumable, then
# checked for exact size, the pinned S3 multipart ETag (8 MiB parts), TDMS
# layout (960 interleaved I16 channels, 15,000 time steps) and the iDAS
# acquisition configuration before it is accepted.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="gdr_egs_collab_exp2_silixa_idas_raw_i16"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
SOURCE_DIR="$DOWNLOAD_DIR/tdms"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
BASE_URL="https://gdr-data-lake.s3.amazonaws.com"
UA="openzl-public-datasets-egs-collab-idas-download/1.0"
EXPECTED_FILES=30
EXPECTED_BYTES=865597440

mkdir -p "$SOURCE_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

# Liveness: one-byte range GET on the first pinned object.
first_key="$(awk -F'\t' 'NR == 2 {print $2}' "$RECIPE_DIR/sources.tsv")"
curl -fsSL --max-time 60 --retry 3 -r 0-0 -o /dev/null -A "$UA" "$BASE_URL/$first_key"

MANIFEST_TMP="$DOWNLOAD_DIR/download_manifest.tsv.tmp"
printf 'key\tfilename\tsize_bytes\tetag\tsha256\turl\n' > "$MANIFEST_TMP"

count=0
total=0
while IFS=$'\t' read -r target_utc key size_bytes etag last_modified; do
  [[ "$target_utc" != "target_utc" ]] || continue
  filename="${key##*/}"
  url="$BASE_URL/$key"
  target="$SOURCE_DIR/$filename"
  part="$target.part"
  if [[ -f "$target" && "$(stat -c %s "$target")" == "$size_bytes" ]]; then
    echo "cache_hit $filename"
    mv "$target" "$part"
  else
    rm -f "$target"
    have=0
    [[ -f "$part" ]] && have="$(stat -c %s "$part")"
    if (( have > size_bytes )); then
      echo "discarding oversized partial $filename ($have bytes)"
      rm -f "$part"
      have=0
    fi
    if (( have < size_bytes )); then
      echo "fetch $filename (resume from $have of $size_bytes bytes)"
      curl -fL -C - --retry 10 --retry-delay 5 --retry-all-errors \
        --speed-limit 1024 --speed-time 120 --connect-timeout 60 \
        -sS -A "$UA" -o "$part" "$url" < /dev/null
    fi
  fi
  actual="$(stat -c %s "$part")"
  if [[ "$actual" != "$size_bytes" ]]; then
    echo "size mismatch $filename expected=$size_bytes actual=$actual" >&2
    exit 1
  fi
  if ! sha256="$(python3 "$RECIPE_DIR/scripts/idas_recipe.py" check-download "$part" "$size_bytes" "$etag" < /dev/null)"; then
    echo "semantic validation failed for $filename; removing it so a re-run refetches" >&2
    rm -f "$part"
    exit 1
  fi
  mv "$part" "$target"
  printf '%s\t%s\t%s\t%s\t%s\t%s\n' "$key" "$filename" "$size_bytes" "$etag" "$sha256" "$url" >> "$MANIFEST_TMP"
  count=$((count + 1))
  total=$((total + size_bytes))
  echo "ok $filename sha256=$sha256 ($count/$EXPECTED_FILES)"
done < "$RECIPE_DIR/sources.tsv"

if [[ "$count" != "$EXPECTED_FILES" || "$total" != "$EXPECTED_BYTES" ]]; then
  echo "unexpected totals files=$count bytes=$total (want $EXPECTED_FILES / $EXPECTED_BYTES)" >&2
  exit 1
fi
mv "$MANIFEST_TMP" "$DOWNLOAD_DIR/download_manifest.tsv"
echo "[$(date -Is)] download done dataset=$DATASET_ID files=$count bytes=$total"
