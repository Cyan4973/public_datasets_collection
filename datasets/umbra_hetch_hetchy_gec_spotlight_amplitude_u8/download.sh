#!/usr/bin/env bash
# Fetch the 14 pinned Umbra Open Data Hetch Hetchy Reservoir 2023 GEC GeoTIFFs
# (1,095,060,408 bytes total) anonymously from the public AWS Open Data bucket
# umbra-open-data-catalog (us-west-2, free anonymous access, no payer header), then reject any file
# that is not the pinned object (exact size, recomputed S3 multipart ETag) or
# whose IFD0 is not the pinned layout (classic TIFF, Compression 1,
# BitsPerSample 8, SamplesPerPixel 1, 512x512 tiles, pinned dims).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="umbra_hetch_hetchy_gec_spotlight_amplitude_u8"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
SOURCES="$RECIPE_DIR/sources.tsv"
mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

# sources.tsv columns (header-checked so a reordering fails loudly).
header="$(head -n1 "$SOURCES")"
[[ "$(cut -f1-4 <<<"$header")" == $'ordinal\tcore\tsize\tetag' && "$(cut -f11 <<<"$header")" == "url" ]] \
  || { echo "unexpected sources.tsv header" >&2; exit 1; }

# Liveness check: one-byte range GET of the first object (keys are %20-encoded).
first_url="$(awk -F'\t' 'NR==2 {print $11}' "$SOURCES")"
curl --fail --silent --show-error --location --max-time 60 --range 0-0 --output /dev/null "$first_url"

while IFS=$'\t' read -r ordinal core size etag url; do
  [[ "$ordinal" == "ordinal" ]] && continue
  target="$DOWNLOAD_DIR/${core}_GEC.tif"
  part="$target.part"
  if [[ -f "$target" && "$(stat -c %s "$target")" == "$size" && "${FORCE_DOWNLOAD:-0}" != "1" ]]; then
    echo "cache_hit ordinal=$ordinal core=$core bytes=$size"
    continue
  fi
  rm -f "$target"
  if [[ -f "$part" && "$(stat -c %s "$part")" -gt "$size" ]]; then rm -f "$part"; fi
  attempt=0
  while [[ ! -f "$part" || "$(stat -c %s "$part")" -lt "$size" ]]; do
    attempt=$((attempt + 1))
    if (( attempt > 10 )); then echo "giving up on $core" >&2; exit 1; fi
    echo "fetch ordinal=$ordinal core=$core bytes=$size attempt=$attempt"
    curl --fail --location --silent --show-error -C - --retry 10 --retry-delay 5 \
      --speed-limit 1024 --speed-time 120 --max-filesize 100000000 \
      --output "$part" "$url" || sleep 5
  done
  [[ "$(stat -c %s "$part")" == "$size" ]] || { echo "size mismatch: $core" >&2; rm -f "$part"; exit 1; }
  mv "$part" "$target"
  echo "fetched ordinal=$ordinal core=$core bytes=$size"
done < <(cut -f1-4,11 "$SOURCES")

# Semantic validation: exact size, S3 multipart ETag recomputed with the
# pinned 8 MiB part size, IFD0 layout (rejects BigTIFF, LZW/other compression,
# non-8-bit, multi-sample, strip layout, non-512 tiles), pinned dims and tile
# count, and a non-constant central tile.
python3 -I "$RECIPE_DIR/scripts/recipe.py" validate --sources "$SOURCES" --download-dir "$DOWNLOAD_DIR"

du -sb "$DOWNLOAD_DIR" | awk '{print "download_dir_bytes=" $1}'
echo "[$(date -Is)] download done dataset=$DATASET_ID"
