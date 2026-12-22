#!/usr/bin/env bash
# Fetch the 18 pinned IMAGE FUV WIC K0 daily CDFs (im_k0_wic, 2000-2005) from
# NASA's anonymous HDRL S3 mirror of SPDF/CDAWeb. Each object is fetched
# resumably, checked against its pinned size and S3 ETag (single-part MD5 or
# 8 MiB multipart MD5) and CDF magic, then every file is parsed to reject
# semantically invalid payloads (structure, variable types, enough eligible
# frames).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="spdf_image_fuv_wic_k0_auroral_raw_pixels_i16"
SOURCE_DIR="$DATA_ROOT/downloads/$DATASET_ID/cdf"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
BUCKET="https://gov-nasa-hdrl-data1.s3.amazonaws.com"
UA="openzl-public-datasets-image-wic-download/1.0"
EXPECTED_COUNT=18
EXPECTED_BYTES=1223936194

mkdir -p "$SOURCE_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

# Liveness: one-byte range GET on the first pinned object.
first_key="$(awk -F'\t' 'NR==2{print $1}' "$RECIPE_DIR/sources.tsv")"
curl --globoff -fsSL --max-time 60 --retry 3 -r 0-0 -o /dev/null "$BUCKET/$first_key"

count=0
bytes=0
fetched=0
while IFS=$'\t' read -r key filename size_bytes etag last_modified; do
  [[ "$key" != "key" ]] || continue
  target="$SOURCE_DIR/$filename"
  if [[ -s "$target" && "$(stat -c %s "$target")" = "$size_bytes" ]] \
     && python3 -I -B "$RECIPE_DIR/scripts/wic_k0.py" etag "$target" "$etag"; then
    echo "[$(date -Is)] present $filename"
  else
    rm -f "$target"
    if [[ -f "$target.part" && "$(stat -c %s "$target.part")" -gt "$size_bytes" ]]; then
      rm -f "$target.part"
    fi
    if [[ -f "$target.part" && "$(stat -c %s "$target.part")" = "$size_bytes" ]]; then
      echo "[$(date -Is)] complete partial $filename"
    else
      echo "[$(date -Is)] fetch $filename ($size_bytes bytes)"
      curl --globoff --fail --silent --show-error --location \
        --retry 10 --retry-delay 5 --retry-all-errors \
        --connect-timeout 30 --speed-limit 1024 --speed-time 120 \
        -C - --user-agent "$UA" \
        --output "$target.part" "$BUCKET/$key"
    fi
    actual="$(stat -c %s "$target.part")"
    if [[ "$actual" != "$size_bytes" ]]; then
      echo "size mismatch $filename expected=$size_bytes actual=$actual" >&2
      rm -f "$target.part"; exit 1
    fi
    if ! python3 -I -B "$RECIPE_DIR/scripts/wic_k0.py" etag "$target.part" "$etag"; then
      echo "ETag mismatch $filename" >&2
      rm -f "$target.part"; exit 1
    fi
    mv "$target.part" "$target"
    fetched=$((fetched + 1))
  fi
  magic="$(head -c 8 "$target" | od -An -tx1 | tr -d ' \n')"
  if [[ "$magic" != "cdf260020000ffff" ]]; then
    echo "not an uncompressed CDF v2.6 payload: $filename magic=$magic" >&2
    exit 1
  fi
  count=$((count + 1))
  bytes=$((bytes + size_bytes))
done < "$RECIPE_DIR/sources.tsv"

[[ "$count" = "$EXPECTED_COUNT" ]] || { echo "unexpected file count $count" >&2; exit 1; }
[[ "$bytes" = "$EXPECTED_BYTES" ]] || { echo "unexpected byte total $bytes" >&2; exit 1; }

stray="$(find "$SOURCE_DIR" -type f ! -name '*.cdf' | head -5)"
[[ -z "$stray" ]] || { echo "stray files in $SOURCE_DIR: $stray" >&2; exit 1; }

# Semantic validation: every file must parse as single-file uncompressed CDF
# v2.6 with rVariables only, WIC_PIXELS CDF_INT2 256x256 record-variant,
# Logical_source im_k0_wic, INSTRUMENT_ID WIC, no CVVR/sparse records, and at
# least 80 frames passing the eligibility rule.
python3 -I -B "$RECIPE_DIR/scripts/wic_k0.py" validate \
  --repo-root "$REPO_ROOT" --data-dir "$DATA_ROOT" --sources "$RECIPE_DIR/sources.tsv"

echo "[$(date -Is)] download done dataset=$DATASET_ID files=$count bytes=$bytes fetched_this_run=$fetched"
