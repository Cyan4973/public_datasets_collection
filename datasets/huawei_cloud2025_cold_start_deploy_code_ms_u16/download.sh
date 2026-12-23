#!/usr/bin/env bash
# Fetch the five Huawei Public Cloud Trace 2025 cold-start event zips
# (R1.zip .. R5.zip, one Google Drive object per region, linked from the
# "Huawei Public cold starts" section of sir-lab/data-release
# README_data_release_2025.md) and validate each one semantically.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="huawei_cloud2025_cold_start_deploy_code_ms_u16"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"

RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

UA="openzl-public-datasets-huawei-cloud2025-coldstart-download/1.0"

# region | Drive file id | byte size | SHA-256 of the zip central directory | whole-file SHA-256
# (2,646 bytes; pins all 32 member names, sizes and CRC-32 values).
# Sizes and central-directory hashes measured by range probes on 2026-12-23
# (Drive last-modified 2025-11-20); whole-file SHA-256 recorded from the
# first full download on 2026-12-23.
RESOURCES=(
  "R1|1mMQtfZNtg-EPmGmGYuOzC5KPbZoXRd8e|489658856|05386de888d5194175afc4059d117fdd41ee941006f7d2a61171e4011432bbc3|643976e10cb2d3efba975e072fc116f13a3ccec58eb2ff91254d3f76ca4af823"
  "R2|1qjnBBH_yEOnxAG5vFPQwx6xyITZrrP8L|149200756|5a8326fea17edcd10b8e53f5c7d622887dd3728c332d8433569cae7e7ce00856|b5bb9105d097fb2805203a553703b297be386f2d85aacc673d3a3b917d59a4c5"
  "R3|1WlUk-tQLao6mU0FoMx9YO2-HIMevEDjX|20636393|fb34ad4cd8d1c311d39468a65a0f4c4b58358ca42f3285a300537962c6b0fbec|3cf5cea4ee81935f5dd8ccccd129da87a298607db318080734827face8f5a49c"
  "R4|1YywoClXTZ1Q0jKfB2Y3Hgu0xh0lrDoBZ|106969021|ce6427980d00e72921ceca32accc5e1521916e9907b46ed693ba7aeef51824cc|d69cb19f880e17f373333216f90ff5db87a9f20096d21c3eb18b767e86b135ba"
  "R5|1ah7nj5fyedMpOeaFgNVA7oMx3815D8BZ|56834610|e6babdf6dc63fc1e1d9e61afdbcc968379c9aa8fe1adb3fcfa90ce29df040c9d|dadea4f0e5df629f016bb30144baf97d996f93ac487a161f713fb7f5f05e8bf0"
)

INVENTORY_ROWS=()
for entry in "${RESOURCES[@]}"; do
  IFS='|' read -r REGION DRIVE_ID EXPECTED_SIZE EXPECTED_CD_SHA256 EXPECTED_SHA256 <<<"$entry"
  URL="https://drive.usercontent.google.com/download?id=${DRIVE_ID}&export=download&confirm=t"
  TARGET="$DOWNLOAD_DIR/$REGION.zip"
  PART="$TARGET.part"

  if [[ -f "$TARGET" ]]; then
    echo "cache_hit $TARGET bytes=$(stat -c %s "$TARGET")"
  else
    # Liveness / interstitial check: a one-byte range GET must return the
    # zip magic's first byte with a non-HTML content type.
    probe_headers="$(mktemp)"
    probe_body="$(mktemp)"
    curl -fsSL --max-time 60 --retry 5 --retry-delay 5 -A "$UA" -r 0-0 \
      -D "$probe_headers" -o "$probe_body" "$URL"
    if grep -qi '^content-type: *text/html' "$probe_headers" || [[ "$(head -c 1 "$probe_body")" != "P" ]]; then
      echo "$REGION: Drive returned an HTML interstitial or non-zip payload; refusing to download" >&2
      sed -n '1,40p' "$probe_headers" >&2
      rm -f "$probe_headers" "$probe_body"
      exit 1
    fi
    grep -i '^content-range\|^content-disposition\|^last-modified' "$probe_headers" || true
    rm -f "$probe_headers" "$probe_body"

    # Drop a partial file that is not a zip prefix (e.g. a saved HTML page)
    # or that is already longer than the pinned size.
    if [[ -f "$PART" ]] && [[ "$(head -c 4 "$PART" | od -An -tx1 | tr -d ' \n')" != "504b0304" ]]; then
      echo "$REGION: discarding invalid partial file $PART"
      rm -f "$PART"
    fi
    if [[ -f "$PART" ]] && (( $(stat -c %s "$PART") > EXPECTED_SIZE )); then
      echo "$REGION: discarding oversized partial file $PART"
      rm -f "$PART"
    fi

    echo "$REGION: fetch url=$URL expected_bytes=$EXPECTED_SIZE"
    curl -fL -C - --retry 10 --retry-delay 5 --retry-all-errors \
      --speed-limit 1024 --speed-time 120 -A "$UA" -o "$PART" "$URL"
    actual="$(stat -c %s "$PART")"
    if [[ "$actual" != "$EXPECTED_SIZE" ]]; then
      echo "$REGION: size mismatch: expected=$EXPECTED_SIZE actual=$actual" >&2
      exit 1
    fi
    python3 -I "$RECIPE_DIR/scripts/validate_zip.py" "$PART" "$REGION" "$EXPECTED_SIZE" "$EXPECTED_CD_SHA256"
    mv "$PART" "$TARGET"
  fi

  python3 -I "$RECIPE_DIR/scripts/validate_zip.py" "$TARGET" "$REGION" "$EXPECTED_SIZE" "$EXPECTED_CD_SHA256"
  SHA256="$(sha256sum "$TARGET" | awk '{print $1}')"
  echo "$REGION: sha256=$SHA256"
  if [[ "$SHA256" != "$EXPECTED_SHA256" ]]; then
    echo "$REGION: whole-file sha256 mismatch: expected=$EXPECTED_SHA256 actual=$SHA256" >&2
    exit 1
  fi
  INVENTORY_ROWS+=("{\"region\": \"$REGION\", \"url\": \"$URL\", \"local_path\": \"downloads/$DATASET_ID/$REGION.zip\", \"bytes\": $(stat -c %s "$TARGET"), \"sha256\": \"$SHA256\", \"central_directory_sha256\": \"$EXPECTED_CD_SHA256\"}")
done

{
  echo "{"
  echo "  \"dataset_id\": \"$DATASET_ID\","
  echo "  \"validated\": true,"
  echo "  \"resources\": ["
  for i in "${!INVENTORY_ROWS[@]}"; do
    sep=","
    (( i == ${#INVENTORY_ROWS[@]} - 1 )) && sep=""
    echo "    ${INVENTORY_ROWS[$i]}$sep"
  done
  echo "  ]"
  echo "}"
} > "$DOWNLOAD_DIR/download_inventory.json"
python3 -I -c 'import json,sys; json.load(open(sys.argv[1]))' "$DOWNLOAD_DIR/download_inventory.json"
echo "[$(date -Is)] download done dataset=$DATASET_ID total_bytes=$(du -cb "$DOWNLOAD_DIR"/R?.zip | tail -1 | cut -f1)"
