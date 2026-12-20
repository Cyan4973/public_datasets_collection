#!/usr/bin/env bash
# Fetch the 18 pinned Capella Space Open Data Stripmap VV SLC GeoTIFFs
# (1,484,903,935 bytes) anonymously from the public AWS Open Data bucket
# capella-open-data (anonymous, no payer header needed), then reject anything that is not the
# pinned, structurally conforming product: exact size, S3 multipart ETag
# (8 MiB parts) recomputed locally, single-IFD classic TIFF with CInt16
# (BitsPerSample 32, SampleFormat 5), Deflate without predictor, 512x512
# tiles, IFD at the pinned tail offset, Capella JSON = SLC / stripmap / VV /
# CInt16 / processor 2.61-2.64 matching sources.tsv, first tile row inflates
# to non-constant pixels.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="capella_sm_vv_slc_cint16_real_component_i16"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
SOURCES="$RECIPE_DIR/sources.tsv"
mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

header="$(head -n1 "$SOURCES")"
[[ "$(cut -f1,2,4,5 <<<"$header")" == $'ordinal\tname\tsize\tetag' && "$(cut -f12 <<<"$header")" == "url" ]] \
  || { echo "unexpected sources.tsv header" >&2; exit 1; }

# Liveness check: one-byte range GET of the first object.
first_url="$(awk -F'\t' 'NR==2 {print $12}' "$SOURCES")"
curl --fail --silent --show-error --location --max-time 60 --range 0-0 --output /dev/null "$first_url"

while IFS=$'\t' read -r ordinal name size etag url; do
  [[ "$ordinal" == "ordinal" ]] && continue
  target="$DOWNLOAD_DIR/$name.tif"
  part="$target.part"
  if [[ -f "$target" && "$(stat -Lc %s "$target")" == "$size" && "${FORCE_DOWNLOAD:-0}" != "1" ]]; then
    echo "cache_hit ordinal=$ordinal name=$name bytes=$size"
    continue
  fi
  rm -f "$target"
  if [[ -f "$part" && "$(stat -c %s "$part")" -gt "$size" ]]; then rm -f "$part"; fi
  attempt=0
  while [[ ! -f "$part" || "$(stat -c %s "$part")" -lt "$size" ]]; do
    attempt=$((attempt + 1))
    if (( attempt > 10 )); then echo "giving up on $name" >&2; exit 1; fi
    echo "fetch ordinal=$ordinal name=$name bytes=$size attempt=$attempt"
    curl --fail --location --silent --show-error -C - --retry 10 --retry-delay 5 \
      --speed-limit 1024 --speed-time 120 --max-filesize 200000000 \
      --output "$part" "$url" || sleep 5
  done
  [[ "$(stat -c %s "$part")" == "$size" ]] || { echo "size mismatch: $name" >&2; rm -f "$part"; exit 1; }
  mv "$part" "$target"
  echo "fetched ordinal=$ordinal name=$name bytes=$size"
done < <(cut -f1,2,4,5,12 "$SOURCES")

python3 -I "$RECIPE_DIR/scripts/recipe.py" validate --sources "$SOURCES" --download-dir "$DOWNLOAD_DIR"

du -sb "$DOWNLOAD_DIR" | awk '{print "download_dir_bytes=" $1}'
echo "[$(date -Is)] download done dataset=$DATASET_ID"
