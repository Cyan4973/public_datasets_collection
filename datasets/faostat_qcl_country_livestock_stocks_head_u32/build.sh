#!/usr/bin/env bash
# Build one little-endian uint32 sample per FAOSTAT reference year (1961-2024)
# of national live-animal stocks in head, from the local pinned QCL bulk zip.
# Local files only; the 545 MB CSV member is streamed, never extracted.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="faostat_qcl_country_livestock_stocks_head_u32"
ZIP="$DATA_ROOT/downloads/$DATASET_ID/Production_Crops_Livestock_E_All_Data_(Normalized).zip"
ZIP_SIZE=33921825
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID"

[ -f "$ZIP" ] || { echo "FATAL: missing $ZIP; run download.sh" >&2; exit 1; }
[ "$(wc -c < "$ZIP" | tr -d ' ')" = "$ZIP_SIZE" ] || { echo "FATAL: size mismatch for $ZIP" >&2; exit 1; }
SHA_PIN="$(sed -n 's/^ZIP_SHA256="\([0-9a-f]*\)"$/\1/p' "$RECIPE_DIR/download.sh")"
if [ -n "$SHA_PIN" ]; then
  [ "$(sha256sum "$ZIP" | cut -d' ' -f1)" = "$SHA_PIN" ] || { echo "FATAL: SHA-256 mismatch for $ZIP" >&2; exit 1; }
  echo "sha256_pin=verified"
fi

python3 -I "$RECIPE_DIR/scripts/build_faostat.py" --zip "$ZIP" --data-root "$DATA_ROOT"

echo "[$(date -Is)] build done dataset=$DATASET_ID"
