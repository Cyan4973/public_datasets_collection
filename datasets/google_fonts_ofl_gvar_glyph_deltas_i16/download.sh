#!/usr/bin/env bash
# Download the pinned Google Fonts OFL variable fonts (UPM 1000, upright, <= 4 MB)
# and each family's OFL.txt at a fixed google/fonts commit.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) ;; *) DATA_DIR="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="google_fonts_ofl_gvar_glyph_deltas_i16"
DOWNLOAD_DIR="$DATA_DIR/downloads/$DATASET_ID"
LOG_DIR="$DATA_DIR/logs/$DATASET_ID"
FONTS_TSV="$RECIPE_DIR/scripts/fonts.tsv"
COMMIT="214da10a99e5a6d390cb7465c4bd217f4d3f41ce"
RAW_ROOT="https://raw.githubusercontent.com/google/fonts/$COMMIT"
mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID commit=$COMMIT"

urlpath() {
  local p="$1"
  p="${p//\[/%5B}"
  p="${p//\]/%5D}"
  printf '%s' "$p"
}

fetch() {
  local url="$1" target="$2" size="$3"
  if [[ -f "$target" ]] && { [[ -z "$size" ]] || [[ "$(stat -c %s "$target")" == "$size" ]]; }; then
    return 0
  fi
  curl --fail --location --silent --show-error -C - --retry 10 --retry-delay 5 \
    --speed-limit 1024 --speed-time 120 --output "$target.part" "$url"
  if [[ -n "$size" ]] && [[ "$(stat -c %s "$target.part")" != "$size" ]]; then
    echo "size mismatch for $target: $(stat -c %s "$target.part") != $size" >&2
    rm -f "$target.part"
    return 1
  fi
  mv "$target.part" "$target"
}

n=0
fetched_bytes=0
while IFS=$'\t' read -r path local_name size_bytes _blob _upm _ofl_blob; do
  [[ "$path" == "path" ]] && continue
  n=$((n + 1))
  family_dir="${path%/*}"
  fetch "$RAW_ROOT/$(urlpath "$path")" "$DOWNLOAD_DIR/$local_name" "$size_bytes"
  fetch "$RAW_ROOT/$family_dir/OFL.txt" "$DOWNLOAD_DIR/${local_name%.ttf}.OFL.txt" ""
  fetched_bytes=$((fetched_bytes + size_bytes))
  if (( n % 50 == 0 )); then
    echo "[$(date -Is)] $n fonts present ($fetched_bytes font bytes)"
  fi
done < "$FONTS_TSV"
echo "[$(date -Is)] $n fonts present ($fetched_bytes font bytes); validating payloads"

# Semantic validation: size, git blob SHA-1 against the pinned commit tree, sfnt
# structure, unitsPerEm == 1000, fvar present, SIL OFL 1.1 text. Invalid files are
# deleted so a re-run refetches them. Writes SHA256SUMS for the record.
python3 -I "$RECIPE_DIR/scripts/gvar_deltas.py" check-downloads \
  --fonts-tsv "$FONTS_TSV" --download-dir "$DOWNLOAD_DIR"

echo "[$(date -Is)] download done dataset=$DATASET_ID"
