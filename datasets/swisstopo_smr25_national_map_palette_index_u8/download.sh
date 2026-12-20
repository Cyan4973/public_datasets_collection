#!/usr/bin/env bash
# Download the 6 pinned Swiss Map Raster 25 'komb' GeoTIFFs listed in
# sources.tsv from data.geo.admin.ch (swisstopo STAC asset hrefs, anonymous
# HTTPS). Each file is fetched resumably into a .part file, then checked
# against the pinned byte size and the SHA-256 published as the STAC asset
# checksum:multihash (prefix 1220 = sha2-256). Then every file is checked for
# meaning: classic little-endian TIFF (BigTIFF fails), IFD0 = 14000x9600,
# 8-bit, 1 sample, LZW, palette, predictor 1, 512x512 tiles, no sparse tiles,
# overview IFDs present, and the pinned (shared) komb colour table; one centre
# tile is LZW-decoded as a smoke test. Re-runs skip validated files.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="swisstopo_smr25_national_map_palette_index_u8"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
SOURCES="$RECIPE_DIR/sources.tsv"
UA="openzl-public-datasets/1.0"
CURL_COMMON=(--fail --silent --show-error --location --retry 10 --retry-delay 5 --retry-all-errors
  --speed-limit 1024 --speed-time 120 --user-agent "$UA")

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

python3 -I "$RECIPE_DIR/scripts/smr_tiff.py" self-test

check_file() {
  local path="$1" size="$2" sha="$3"
  [[ -f "$path" ]] || return 1
  [[ "$(stat -c %s "$path")" == "$size" ]] || return 1
  [[ "$(sha256sum "$path" | cut -d' ' -f1)" == "$sha" ]]
}

# Liveness: one-byte range GET on the first pinned asset.
first_url="$(awk -F'\t' 'NR==2{print $5}' "$SOURCES")"
curl "${CURL_COMMON[@]}" --max-time 120 --range 0-0 --output /dev/null "$first_url"
echo "liveness=ok"

total=0
while IFS=$'\t' read -r sheet year item_id asset_name url size sha256 _rest; do
  [[ "$sheet" == "sheet" ]] && continue
  target="$DOWNLOAD_DIR/$asset_name"
  total=$((total + size))
  if check_file "$target" "$size" "$sha256"; then
    echo "validated existing $asset_name"
    continue
  fi
  rm -f "$target"
  ok=0
  for attempt in 1 2 3; do
    echo "fetch sheet=$sheet edition=$year $url (attempt $attempt)"
    if curl "${CURL_COMMON[@]}" --continue-at - --output "$target.part" "$url"; then
      ok=1; break
    fi
    # A 416 on an already complete .part also lands here; fall through to the size check.
    if [[ -f "$target.part" && "$(stat -c %s "$target.part")" == "$size" ]]; then
      ok=1; break
    fi
    sleep $((attempt * 15))
  done
  [[ "$ok" == 1 ]] || { echo "FATAL: download failed for $asset_name" >&2; exit 1; }
  got_size="$(stat -c %s "$target.part")"
  if [[ "$got_size" != "$size" ]]; then
    echo "FATAL: $asset_name size $got_size != pinned $size" >&2
    [[ "$got_size" -gt "$size" ]] && rm -f "$target.part"
    exit 1
  fi
  got_sha="$(sha256sum "$target.part" | cut -d' ' -f1)"
  if [[ "$got_sha" != "$sha256" ]]; then
    echo "FATAL: $asset_name sha256 $got_sha != pinned $sha256 (STAC checksum:multihash)" >&2
    rm -f "$target.part"
    exit 1
  fi
  mv "$target.part" "$target"
  echo "downloaded $asset_name bytes=$size sha256=ok"
done < "$SOURCES"

python3 -I "$RECIPE_DIR/scripts/build_smr.py" validate --sources "$SOURCES" --download-dir "$DOWNLOAD_DIR"

cp "$SOURCES" "$DOWNLOAD_DIR/download_inventory.tsv"
echo "[$(date -Is)] download done dataset=$DATASET_ID bytes=$total"
