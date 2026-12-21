#!/usr/bin/env bash
# Fetch the pinned README/LICENSE and the 212 pinned MagicaVoxel .vox files
# (vox/*.vox with >= 1000 XYZI voxels) from raw.githubusercontent.com at a
# fixed commit, then validate size, git blob id and strict .vox structure.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="github_mmmm_magicavoxel_palette_index_volumes_u8"
COMMIT="149a03053a1992cdfbd1a1cc041598f4aea53e75"
RAW_BASE="https://raw.githubusercontent.com/mikelovesrobots/mmmm/$COMMIT"
README_SHA256="a24037966aede709254bec77161859b4b22ca7bd1920c186b01debf1b116fc7d"
LICENSE_SHA256="97cd45fb55b06b8d3537ef67c3cd61070c82aaee51410f535b9bf5fd933fc360"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
VOX_DIR="$DOWNLOAD_DIR/vox"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
UA="openzl-public-datasets-mmmm-vox/1.0"

mkdir -p "$VOX_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID commit=$COMMIT"

fetch() {
  local url="$1" out="$2"
  rm -f "$out.part"
  curl --fail --silent --show-error --location \
    --retry 8 --retry-delay 3 --retry-all-errors \
    --connect-timeout 30 --speed-limit 1024 --speed-time 60 \
    --user-agent "$UA" --output "$out.part" "$url"
  mv "$out.part" "$out"
}

for doc in README.md LICENSE; do
  [ -s "$DOWNLOAD_DIR/$doc" ] || fetch "$RAW_BASE/$doc" "$DOWNLOAD_DIR/$doc"
done
printf '%s  %s\n%s  %s\n' "$README_SHA256" "$DOWNLOAD_DIR/README.md" \
  "$LICENSE_SHA256" "$DOWNLOAD_DIR/LICENSE" | sha256sum --check --status || {
  echo "FATAL: README.md/LICENSE checksum mismatch at pinned commit" >&2; exit 1; }
grep -q '^This work is licensed under Creative Commons Attribution 4.0 International' "$DOWNLOAD_DIR/LICENSE" || {
  echo "FATAL: LICENSE does not carry the CC BY 4.0 grant" >&2; exit 1; }
grep -q 'These models are licensed under Creative Commons Attribution 4.0 International' "$DOWNLOAD_DIR/README.md" || {
  echo "FATAL: README licensing paragraph missing" >&2; exit 1; }
echo "license_ok=CC-BY-4.0"

fetched=0
cached=0
while IFS=$'\t' read -r name size blob _x _y _z _n; do
  [ "$name" = "file" ] && continue
  out="$VOX_DIR/$name"
  if [ -f "$out" ] && [ "$(wc -c < "$out" | tr -d ' ')" = "$size" ]; then
    cached=$((cached + 1))
    continue
  fi
  fetch "$RAW_BASE/vox/$name" "$out"
  fetched=$((fetched + 1))
done < "$RECIPE_DIR/sources.tsv"
echo "vox_files fetched=$fetched cached=$cached"

# Reject anything not in the pin (stale extras would never be built, but keep
# the download directory exactly equal to the declared resources).
extra="$(comm -13 <(tail -n +2 "$RECIPE_DIR/sources.tsv" | cut -f1 | sort) <(ls "$VOX_DIR" | sort) || true)"
if [ -n "$extra" ]; then
  echo "FATAL: undeclared files in $VOX_DIR: $extra" >&2
  exit 1
fi

python3 -I "$RECIPE_DIR/scripts/magicavoxel.py" check-downloads \
  --sources "$RECIPE_DIR/sources.tsv" --vox-dir "$VOX_DIR"
echo "[$(date -Is)] download done dataset=$DATASET_ID bytes=$(du -sb "$DOWNLOAD_DIR" | cut -f1)"
