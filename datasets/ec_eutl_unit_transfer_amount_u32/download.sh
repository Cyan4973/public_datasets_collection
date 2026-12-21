#!/usr/bin/env bash
# Fetch the EUTL public transaction extract (transactions_eutl_2026.zip,
# extract date 2026-10-06) from the European Commission.
#  1. read the current 'Transactions' URL from the Union Registry
#     api/data-download JSON and require it to equal the pinned URL;
#  2. curl the zip (resumable, stall-based abort) into a .part file;
#  3. validate: pinned size, central directory (member names, method 14 LZMA,
#     CRC32, sizes), README line count and extract date, NOTESD header, and a
#     full CRC32 decode of every member; then rename and record sha256.
# If upstream replaced the extract (new URL, size or CRC) this fails loudly:
# update scripts/pins.json and the manifest after review.
set -euo pipefail
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="ec_eutl_unit_transfer_amount_u32"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
DL_DIR="$DATA_ROOT/downloads/$DATASET_ID"
mkdir -p "$LOG_DIR" "$DL_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1

TOOL="$RECIPE_DIR/scripts/eutl.py"
pin() { python3 -I -c 'import json,sys; print(json.load(open(sys.argv[1]))[sys.argv[2]])' "$RECIPE_DIR/scripts/pins.json" "$1"; }
API="$(pin data_download_api)"
ZIP_URL="$(pin zip_url)"
ZIP_NAME="$(pin zip_local_name)"
ZIP_SIZE="$(pin zip_size)"
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"
python3 -I "$TOOL" selftest

# 1. discover the current Transactions URL
curl -fsS -L --retry 5 --retry-delay 5 --connect-timeout 30 --max-time 120 \
  -o "$DL_DIR/data_download.json.part" "$API"
mv "$DL_DIR/data_download.json.part" "$DL_DIR/data_download.json"
CUR_URL="$(python3 -I "$TOOL" resolve-url --json "$DL_DIR/data_download.json" --recipe-dir "$RECIPE_DIR")"
echo "api/data-download Transactions url: $CUR_URL"
if [[ "$CUR_URL" != "$ZIP_URL" ]]; then
  echo "FATAL: Transactions URL changed upstream (pinned $ZIP_URL); a new extract was published. Re-pin scripts/pins.json." >&2
  exit 1
fi

# 2. fetch (resumable)
target="$DL_DIR/$ZIP_NAME"
if [[ -f "$target" ]] && [[ "$(stat -c %s "$target")" == "$ZIP_SIZE" ]] \
   && python3 -I "$TOOL" validate-zip --zip "$target" --recipe-dir "$RECIPE_DIR"; then
  echo "cache_hit $ZIP_NAME"
else
  rm -f "$target"
  if [[ -f "$target.part" ]] && (( $(stat -c %s "$target.part") > ZIP_SIZE )); then
    rm -f "$target.part"
  fi
  ok=0
  for attempt in 1 2 3; do
    if curl -fL -C - --retry 10 --retry-delay 5 --retry-all-errors \
         --connect-timeout 30 --speed-limit 1024 --speed-time 120 \
         -o "$target.part" "$ZIP_URL"; then
      ok=1; break
    fi
    echo "curl attempt $attempt failed; resuming" >&2
    sleep $((attempt * 10))
  done
  [[ "$ok" == 1 ]] || { echo "FATAL: download failed" >&2; exit 1; }
  got="$(stat -c %s "$target.part")"
  if [[ "$got" != "$ZIP_SIZE" ]]; then
    echo "FATAL: downloaded $got bytes, pinned $ZIP_SIZE (extract replaced upstream?)" >&2
    rm -f "$target.part"
    exit 1
  fi
  # 3. semantic validation (also decodes every member fully and checks CRC32)
  if ! python3 -I "$TOOL" validate-zip --zip "$target.part" --recipe-dir "$RECIPE_DIR"; then
    echo "FATAL: payload failed validation; removing" >&2
    rm -f "$target.part"
    exit 1
  fi
  mv "$target.part" "$target"
fi
(cd "$DL_DIR" && sha256sum "$ZIP_NAME" data_download.json > SHA256SUMS)
cat "$DL_DIR/SHA256SUMS"
echo "[$(date -Is)] download done bytes=$(stat -c %s "$target") extract_date=$(pin extract_date)"
