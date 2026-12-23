#!/usr/bin/env bash
# Download the 14 pinned Noto Sans/Serif CJK JP static OTF fonts and the two
# OFL LICENSE files from notofonts/noto-cjk at a fixed commit.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) ;; *) DATA_DIR="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="github_notofonts_noto_cjk_jp_cff_outline_path_delta_i16"
DOWNLOAD_DIR="$DATA_DIR/downloads/$DATASET_ID"
LOG_DIR="$DATA_DIR/logs/$DATASET_ID"
FONTS_TSV="$RECIPE_DIR/scripts/fonts.tsv"
COMMIT="f8d157532fbfaeda587e826d4cd5b21a49186f7c"
RAW_ROOT="https://raw.githubusercontent.com/notofonts/noto-cjk/$COMMIT"
mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID commit=$COMMIT"

fetch() {
  local url="$1" target="$2" size="$3"
  if [[ -f "$target" ]] && [[ "$(stat -c %s "$target")" == "$size" ]]; then
    echo "present: ${target##*/}"
    return 0
  fi
  rm -f "$target"
  if [[ -f "$target.part" ]] && (( $(stat -c %s "$target.part") > size )); then
    rm -f "$target.part"
  fi
  curl --fail --location --silent --show-error -C - --retry 10 --retry-delay 5 \
    --speed-limit 1024 --speed-time 120 --output "$target.part" "$url"
  local got
  got="$(stat -c %s "$target.part")"
  if [[ "$got" != "$size" ]]; then
    echo "size mismatch for ${target##*/}: $got != $size" >&2
    rm -f "$target.part"
    return 1
  fi
  mv "$target.part" "$target"
  echo "fetched: ${target##*/} ($size bytes)"
}

total=0
while IFS=$'\t' read -r path local_name size_bytes _sha256 _blob _style; do
  [[ "$path" == "path" ]] && continue
  fetch "$RAW_ROOT/$path" "$DOWNLOAD_DIR/$local_name" "$size_bytes"
  total=$((total + size_bytes))
done < "$FONTS_TSV"
fetch "$RAW_ROOT/Sans/LICENSE" "$DOWNLOAD_DIR/Sans_LICENSE" 4301
fetch "$RAW_ROOT/Serif/LICENSE" "$DOWNLOAD_DIR/Serif_LICENSE" 4301
echo "[$(date -Is)] $total font bytes present; validating payloads"

# Semantic validation: size, SHA-256 and git blob SHA-1 against the pin, 'OTTO'
# sfnt magic, presence of the 'CFF ' table, unitsPerEm == 1000, and the exact
# SIL OFL 1.1 LICENSE text. Invalid files are deleted so a re-run refetches them.
python3 -I "$RECIPE_DIR/scripts/cff_paths.py" check-downloads --delete-invalid \
  --fonts-tsv "$FONTS_TSV" --download-dir "$DOWNLOAD_DIR"

echo "[$(date -Is)] download done dataset=$DATASET_ID"
