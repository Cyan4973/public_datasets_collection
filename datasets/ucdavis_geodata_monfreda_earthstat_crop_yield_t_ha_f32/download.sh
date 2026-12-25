#!/usr/bin/env bash
# Download the single EarthStat / Monfreda 2008 YieldPerHectare zip from the
# UC Davis geodata mirror (20,209,410 bytes, 172 per-crop GeoTIFFs + the
# METADATA pdf) and reject any payload whose size, zip central directory
# (sha256-pinned, 173 entries), crop table (crops.tsv: member sizes, CRC-32,
# offsets) or TIFF headers of the 80 selected crops differ from what the recipe
# was written against. Every selected member is inflated and CRC-checked.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="ucdavis_geodata_monfreda_earthstat_crop_yield_t_ha_f32"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
mkdir -p "$LOG_DIR" "$DOWNLOAD_DIR"

RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"
export PYTHONDONTWRITEBYTECODE=1

URL="https://geodata.ucdavis.edu/geodata/crops/monfreda/Monfreda_YieldPerHectare.zip"
EXPECTED_SIZE=20209410
# Full-file sha256, pinned from the first validated download (2026-12-24); the
# central directory sha256 and per-member CRC-32 (scripts/monfreda.py,
# crops.tsv) are checked as well.
EXPECTED_SHA256="195b750384050b2bdd8579f9e3f86ca0ed341f357ff786c9650fcc92ba54a3e8"
OUT="$DOWNLOAD_DIR/Monfreda_YieldPerHectare.zip"
TOOL="$RECIPE_DIR/scripts/monfreda.py"
UA="openzl-public-datasets/1.0 ($DATASET_ID)"

python3 -I "$TOOL" selftest

check_sha() {
  local got
  got="$(sha256sum "$1" | cut -d ' ' -f1)"
  echo "sha256 $got"
  if [ -n "$EXPECTED_SHA256" ] && [ "$got" != "$EXPECTED_SHA256" ]; then
    echo "FATAL: sha256 $got != pinned $EXPECTED_SHA256" >&2
    return 1
  fi
}

if [ "${FORCE_DOWNLOAD:-0}" != "1" ] && [ -f "$OUT" ] \
    && python3 -I "$TOOL" check-zip "$OUT" "$RECIPE_DIR/crops.tsv" && check_sha "$OUT"; then
  echo "cache_hit $OUT"
else
  rm -f "$OUT"
  part="$OUT.part"
  if [ -f "$part" ] && [ "$(stat -c %s "$part")" -gt "$EXPECTED_SIZE" ]; then
    rm -f "$part"
  fi
  if [ ! -f "$part" ] || [ "$(stat -c %s "$part")" -lt "$EXPECTED_SIZE" ]; then
    curl -fL -C - --retry 10 --retry-delay 5 --retry-all-errors --connect-timeout 30 \
      --speed-limit 1024 --speed-time 120 -A "$UA" -o "$part" "$URL"
  fi
  size="$(stat -c %s "$part")"
  if [ "$size" -ne "$EXPECTED_SIZE" ]; then
    echo "FATAL: downloaded $size bytes, expected $EXPECTED_SIZE (rerun to resume)" >&2
    exit 1
  fi
  if ! python3 -I "$TOOL" check-zip "$part" "$RECIPE_DIR/crops.tsv" || ! check_sha "$part"; then
    echo "FATAL: payload failed validation; removing it" >&2
    rm -f "$part"
    exit 1
  fi
  mv "$part" "$OUT"
fi

printf 'file\tsize_bytes\tsha256\turl\n%s\t%s\t%s\t%s\n' "Monfreda_YieldPerHectare.zip" \
  "$(stat -c %s "$OUT")" "$(sha256sum "$OUT" | cut -d ' ' -f1)" "$URL" > "$DOWNLOAD_DIR/download_receipt.tsv"
cat "$DOWNLOAD_DIR/download_receipt.tsv"
echo "[$(date -Is)] download done dataset=$DATASET_ID"
