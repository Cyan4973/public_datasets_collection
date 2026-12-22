#!/usr/bin/env bash
# Download the pinned FAOSTAT QCL bulk zip
# "Production_Crops_Livestock_E_All_Data_(Normalized).zip" (33,921,825 bytes,
# Last-Modified Wed, 31 Dec 2025 11:33:28 GMT) and the small bulk catalog
# datasets_E.json, then validate the payload semantically.
#
# Pins: byte size, the CSV member CRC-32 / sizes from the zip central
# directory (zipfile re-checks the CRC over the full 545 MB stream), and the
# SHA-256 of the zip (ZIP_SHA256 below; recorded from the first driver
# download, empty means "log only"). FAOSTAT republishes QCL about once a
# year under the same URL: any drift fails here and the recipe must be
# re-pinned deliberately (scripts/policy.py, manifest.toml, README.md).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="faostat_qcl_country_livestock_stocks_head_u32"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
ZIP_NAME="Production_Crops_Livestock_E_All_Data_(Normalized).zip"
ZIP_URL="https://bulks-faostat.fao.org/production/Production_Crops_Livestock_E_All_Data_(Normalized).zip"
ZIP_SIZE=33921825
ZIP_LAST_MODIFIED="Wed, 31 Dec 2025 11:33:28 GMT"
ZIP_SHA256="c5835418c18f9322e7decbd6800f93a216eaae3cdfa31acb08f0518c0c6d6853"
CATALOG_URL="https://bulks-faostat.fao.org/production/datasets_E.json"
UA="openzl-public-datasets-faostat-qcl/1.0"

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID url=$ZIP_URL"

file_size() { wc -c < "$1" | tr -d ' '; }

# --- Advisory metadata: bulk catalog + Last-Modified -------------------------
if curl --fail --location --silent --show-error --max-time 120 --retry 3 --retry-delay 5 \
     --user-agent "$UA" -o "$DOWNLOAD_DIR/datasets_E.json.part" "$CATALOG_URL"; then
  mv "$DOWNLOAD_DIR/datasets_E.json.part" "$DOWNLOAD_DIR/datasets_E.json"
  echo "catalog=datasets_E.json bytes=$(file_size "$DOWNLOAD_DIR/datasets_E.json")"
else
  rm -f "$DOWNLOAD_DIR/datasets_E.json.part"
  echo "WARNING: could not fetch datasets_E.json (advisory only)"
fi
lm="$(curl --fail --location --silent --show-error --max-time 60 --head --user-agent "$UA" "$ZIP_URL" \
      | tr -d '\r' | awk -F': ' 'tolower($1)=="last-modified"{print $2}' | tail -n1 || true)"
echo "remote_last_modified=$lm"
if [ -n "$lm" ] && [ "$lm" != "$ZIP_LAST_MODIFIED" ]; then
  echo "WARNING: remote Last-Modified '$lm' differs from pinned '$ZIP_LAST_MODIFIED'; size/CRC/SHA checks decide"
fi

# --- Transfer (resumable, stall-bounded) --------------------------------------
out="$DOWNLOAD_DIR/$ZIP_NAME"
part="$out.part"
if [ -f "$out" ] && [ "$(file_size "$out")" = "$ZIP_SIZE" ] && [ "${FORCE_DOWNLOAD:-0}" != "1" ]; then
  echo "cache_hit file=$ZIP_NAME bytes=$ZIP_SIZE"
else
  rm -f "$out"
  ok=0
  for attempt in 1 2 3 4 5; do
    if [ -f "$part" ] && [ "$(file_size "$part")" -gt "$ZIP_SIZE" ]; then rm -f "$part"; fi
    if [ -f "$part" ] && [ "$(file_size "$part")" = "$ZIP_SIZE" ]; then ok=1; break; fi
    echo "downloading attempt=$attempt have=$( [ -f "$part" ] && file_size "$part" || echo 0) expected_bytes=$ZIP_SIZE"
    if curl --fail --location --silent --show-error -C - \
         --retry 10 --retry-delay 5 --retry-all-errors \
         --speed-limit 1024 --speed-time 120 \
         --user-agent "$UA" --output "$part" "$ZIP_URL"; then
      if [ "$(file_size "$part")" = "$ZIP_SIZE" ]; then ok=1; break; fi
      echo "WARNING: got $(file_size "$part") bytes, pinned $ZIP_SIZE"
    fi
    sleep 10
  done
  if [ "$ok" != 1 ]; then
    echo "FATAL: could not fetch $ZIP_NAME with the pinned size $ZIP_SIZE (republished upstream?)" >&2
    exit 1
  fi
  mv "$part" "$out"
fi

got_sha="$(sha256sum "$out" | cut -d' ' -f1)"
echo "sha256=$got_sha"
if [ -n "$ZIP_SHA256" ]; then
  if [ "$got_sha" != "$ZIP_SHA256" ]; then
    echo "FATAL: SHA-256 drift for $ZIP_NAME: $got_sha != pinned $ZIP_SHA256" >&2
    exit 1
  fi
  echo "sha256_pin=verified"
else
  echo "sha256_pin=unset (size + CRC-32 pins enforced below)"
fi

# --- Semantic validation -----------------------------------------------------
# Zip member set, CRC-32/size pins, exact CSV header, 14 fields per row,
# element 5111 always 'Stocks'/'An', only the 10 species + 2 aggregate items,
# integer values < 2^32, years 1961..2024, known area codes.
python3 -I "$RECIPE_DIR/scripts/validate_download.py" --zip "$out" \
  --datasets-json "$DOWNLOAD_DIR/datasets_E.json"

echo "[$(date -Is)] download done dataset=$DATASET_ID bytes=$ZIP_SIZE"
