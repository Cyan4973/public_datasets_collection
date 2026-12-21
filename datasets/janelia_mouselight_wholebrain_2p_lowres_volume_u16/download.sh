#!/usr/bin/env bash
# Fetch the 10 pinned MouseLight default.0.tif volumes (channel 0 only) plus
# the license/README evidence, and validate every TIFF (size, S3 ETag MD5,
# II/uint16/1-sample/uncompressed/chunky layout, pinned geometry).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
DATASET_ID="janelia_mouselight_wholebrain_2p_lowres_volume_u16"
DOWNLOAD_DIR="$REPO_ROOT/$DATA_DIR/downloads/$DATASET_ID"
TIF_DIR="$DOWNLOAD_DIR/tif"
LOG_DIR="$REPO_ROOT/$DATA_DIR/logs/$DATASET_ID"
UA="openzl-public-datasets-mouselight-imagery-download/1.0"
TOOL="$RECIPE_DIR/scripts/mouselight_tif.py"

mkdir -p "$TIF_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

python3 -I "$TOOL" selftest

# License evidence: AWS Open Data Registry entry for the bucket.
curl --fail --silent --show-error --location --retry 5 --retry-delay 5 --max-time 120 \
  --user-agent "$UA" --output "$DOWNLOAD_DIR/janelia-mouselight.yaml.part" \
  "https://raw.githubusercontent.com/awslabs/open-data-registry/main/datasets/janelia-mouselight.yaml"
grep -q 'arn:aws:s3:::janelia-mouselight-imagery' "$DOWNLOAD_DIR/janelia-mouselight.yaml.part" || {
  echo "registry YAML no longer references the janelia-mouselight-imagery bucket" >&2; exit 1; }
grep -q 'License: "\[Creative Commons Attribution 4.0 International\](https://creativecommons.org/licenses/by/4.0/)"' \
  "$DOWNLOAD_DIR/janelia-mouselight.yaml.part" || {
  echo "registry YAML no longer declares CC BY 4.0" >&2; exit 1; }
mv "$DOWNLOAD_DIR/janelia-mouselight.yaml.part" "$DOWNLOAD_DIR/janelia-mouselight.yaml"

# Bucket README documenting default.0.tif semantics.
curl --fail --silent --show-error --location --retry 5 --retry-delay 5 --max-time 120 \
  --user-agent "$UA" --output "$DOWNLOAD_DIR/bucket_README.md.part" \
  "https://janelia-mouselight-imagery.s3.amazonaws.com/README.md"
grep -q 'default.0.tif' "$DOWNLOAD_DIR/bucket_README.md.part" || {
  echo "bucket README no longer documents default.0.tif" >&2; exit 1; }
mv "$DOWNLOAD_DIR/bucket_README.md.part" "$DOWNLOAD_DIR/bucket_README.md"

plan="$DOWNLOAD_DIR/download_plan.tsv"
printf 'date\tkey\tsize_bytes\ts3_etag\tsha256\turl\n' > "$plan"
count=0
bytes=0
while IFS=$'\t' read -r date key size_bytes etag last_modified width height pages value_count url; do
  [[ "$date" != "date" ]] || continue
  target="$TIF_DIR/${date}__default.0.tif"
  part="$target.part"
  case "$key" in
    images/*/default.0.tif) ;;
    *) echo "refusing non-channel-0 key $key" >&2; exit 1 ;;
  esac
  if [[ -s "$target" && "$(stat -c %s "$target")" = "$size_bytes" ]]; then
    echo "cache_hit date=$date bytes=$size_bytes"
  else
    if [[ -e "$part" && "$(stat -c %s "$part")" -gt "$size_bytes" ]]; then
      echo "discarding oversized partial $part"
      : > "$part"
    fi
    if [[ ! -e "$part" || "$(stat -c %s "$part")" != "$size_bytes" ]]; then
      echo "fetch date=$date bytes=$size_bytes key=$key"
      curl --fail --location --silent --show-error -C - \
        --retry 10 --retry-delay 5 --retry-all-errors \
        --speed-limit 1024 --speed-time 120 \
        --user-agent "$UA" --output "$part" "$url"
    fi
    actual="$(stat -c %s "$part")"
    [[ "$actual" = "$size_bytes" ]] || {
      echo "size mismatch date=$date expected=$size_bytes actual=$actual" >&2; exit 1; }
    mv "$part" "$target"
  fi
  # Semantic validation: ETag (MD5, multipart-aware) and full TIFF IFD walk.
  result="$(python3 -I "$TOOL" check-file --repo-root "$REPO_ROOT" --data-dir "$DATA_DIR" \
    --sources "$RECIPE_DIR/sources.tsv" --file "$target" --date "$date")" || {
    echo "validation failed for $target; removing it" >&2; rm -f "$target"; exit 1; }
  echo "$result"
  sha256="${result##*sha256=}"
  printf '%s\t%s\t%s\t%s\t%s\t%s\n' "$date" "$key" "$size_bytes" "$etag" "$sha256" "$url" >> "$plan"
  count=$((count + 1))
  bytes=$((bytes + size_bytes))
done < "$RECIPE_DIR/sources.tsv"

[[ "$count" = 10 ]] || { echo "unexpected file count $count" >&2; exit 1; }
[[ "$bytes" = 699636864 ]] || { echo "unexpected byte total $bytes" >&2; exit 1; }
echo "[$(date -Is)] download done dataset=$DATASET_ID files=$count bytes=$bytes"
