#!/usr/bin/env bash
# Download the pinned static Google Fonts TTFs that carry an 'hdmx' table, plus
# each family's licence text, at a fixed google/fonts commit (raw.githubusercontent.com).
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) ;; *) DATA_DIR="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="google_fonts_static_ttf_hdmx_device_advance_width_u8"
DOWNLOAD_DIR="$DATA_DIR/downloads/$DATASET_ID"
LOG_DIR="$DATA_DIR/logs/$DATASET_ID"
FONTS_TSV="$RECIPE_DIR/scripts/fonts.tsv"
COMMIT="ba5b6e57f9ba58c967fbe54dafb5eaa12fcc77c9"
RAW_ROOT="https://raw.githubusercontent.com/google/fonts/$COMMIT"
mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID commit=$COMMIT"

fetch() {
  local url="$1" target="$2" size="$3"
  if [[ -f "$target" ]] && { [[ -z "$size" ]] || [[ "$(stat -c %s "$target")" == "$size" ]]; }; then
    return 0
  fi
  curl --fail --location --silent --show-error -C - --retry 10 --retry-delay 5 \
    --retry-all-errors --speed-limit 1024 --speed-time 120 --output "$target.part" "$url"
  if [[ -n "$size" ]] && [[ "$(stat -c %s "$target.part")" != "$size" ]]; then
    echo "size mismatch for $target: $(stat -c %s "$target.part") != $size" >&2
    rm -f "$target.part"
    return 1
  fi
  mv "$target.part" "$target"
}

n=0
bytes=0
while IFS=$'\t' read -r path local_name size_bytes _blob lic_path lic_local _rest; do
  [[ "$path" == "path" ]] && continue
  n=$((n + 1))
  fetch "$RAW_ROOT/$path" "$DOWNLOAD_DIR/$local_name" "$size_bytes"
  fetch "$RAW_ROOT/$lic_path" "$DOWNLOAD_DIR/$lic_local" ""
  bytes=$((bytes + size_bytes))
  if (( n % 25 == 0 )); then
    echo "[$(date -Is)] $n fonts present ($bytes font bytes)"
  fi
done < "$FONTS_TSV"
echo "[$(date -Is)] $n fonts present ($bytes font bytes); validating payloads"

# Semantic validation: size, git blob SHA-1 (the commit tree's content hash),
# sfnt directory, strict hdmx parse and pinned hdmx offset/length/checksum/SHA-256,
# licence blob SHA-1 and OFL-1.1 / Apache-2.0 text. Invalid files are deleted so a
# re-run refetches them. Writes SHA256SUMS.
python3 -I "$RECIPE_DIR/scripts/hdmx.py" check-downloads \
  --fonts-tsv "$FONTS_TSV" --download-dir "$DOWNLOAD_DIR"

echo "[$(date -Is)] download done dataset=$DATASET_ID"
