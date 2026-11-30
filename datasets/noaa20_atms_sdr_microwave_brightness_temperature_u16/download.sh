#!/usr/bin/env bash
# Download the 2,000 pinned NOAA-20 ATMS SDR granules (granules.tsv) from the
# NOAA NODD S3 bucket (anonymous HTTPS). Every file is size- and MD5-checked on
# arrival, then all files are validated semantically (HDF5 user-block
# identity, full decode of BrightnessTemperature, pinned
# BrightnessTemperatureFactors). Re-runs skip files already present.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="noaa20_atms_sdr_microwave_brightness_temperature_u16"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
BUCKET="https://noaa-nesdis-n20-pds.s3.amazonaws.com"
LICENSE_URL="https://raw.githubusercontent.com/awslabs/open-data-registry/main/datasets/noaa-jpss.yaml"
INVENTORY="$RECIPE_DIR/granules.tsv"
TOOL="$RECIPE_DIR/scripts/atms_sdr.py"
EXPECTED_COUNT=2000

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

# License evidence: the AWS Open Data registry entry for noaa-jpss must still
# list ATMS-SDR, the n20 bucket and the NODD open-data license statement.
license_file="$DOWNLOAD_DIR/noaa-jpss.yaml"
curl -fsSL --retry 5 --retry-delay 3 --max-time 120 --max-filesize 1000000 \
  -o "$license_file.part" "$LICENSE_URL"
mv "$license_file.part" "$license_file"
grep -qE -- '^[[:space:]]*- ATMS-SDR[[:space:]]*$' "$license_file" || { echo "FATAL: registry YAML no longer lists ATMS-SDR" >&2; exit 1; }
grep -q "NOAA data disseminated through NODD are open to the public and can be used as desired" "$license_file" \
  || { echo "FATAL: NODD license statement changed" >&2; exit 1; }
grep -q "arn:aws:s3:::noaa-nesdis-n20-pds" "$license_file" \
  || { echo "FATAL: registry YAML no longer covers noaa-nesdis-n20-pds" >&2; exit 1; }
echo "license_check=ok (NODD open data, attribution requested)"

fetch() {  # key size md5
  local key="$1" size="$2" md5="$3"
  local dest="$DOWNLOAD_DIR/${key##*/}"
  local attempt got
  for attempt in 1 2 3; do
    rm -f "$dest.part"
    curl -fL --retry 5 --retry-delay 5 --retry-all-errors --connect-timeout 30 \
      --speed-limit 1024 --speed-time 60 --max-time 600 --max-filesize $((size + 1024)) \
      -sS -o "$dest.part" "$BUCKET/$key" || true
    if [ -f "$dest.part" ] && [ "$(stat -c %s "$dest.part")" = "$size" ]; then
      got="$(md5sum "$dest.part" | cut -d' ' -f1)"
      if [ "$got" = "$md5" ]; then
        mv "$dest.part" "$dest"
        return 0
      fi
      echo "MD5 mismatch for ${key##*/} (attempt $attempt): $got != $md5"
    else
      echo "size mismatch or transfer failure for ${key##*/} (attempt $attempt)"
    fi
  done
  rm -f "$dest.part"
  echo "FATAL: could not fetch $key" >&2
  return 1
}

count=0
fetched=0
total=0
while IFS=$'\t' read -r key size md5 <&3; do
  case "$key" in ''|'#'*) continue ;; esac
  count=$((count + 1))
  total=$((total + size))
  dest="$DOWNLOAD_DIR/${key##*/}"
  if [ -f "$dest" ] && [ "${FORCE_DOWNLOAD:-0}" != "1" ] && [ "$(stat -c %s "$dest")" = "$size" ]; then
    continue
  fi
  fetch "$key" "$size" "$md5"
  fetched=$((fetched + 1))
  if [ $((fetched % 100)) = 0 ]; then
    echo "[$(date -Is)] fetched $fetched new granules (inventory position $count)"
  fi
done 3< "$INVENTORY"
[ "$count" = "$EXPECTED_COUNT" ] || { echo "FATAL: inventory has $count granules, expected $EXPECTED_COUNT" >&2; exit 1; }
echo "transfer pass done: inventory=$count newly_fetched=$fetched pinned_bytes=$total"

# Semantic validation of every file; invalid ones are deleted and fetched once more.
bad_file="$DOWNLOAD_DIR/invalid_keys.txt"
for pass in 1 2; do
  python3 -I "$TOOL" check-all --inventory "$INVENTORY" --downloads "$DOWNLOAD_DIR" \
    --bad-out "$bad_file" --sha-out "$DOWNLOAD_DIR/observed_sha256.tsv"
  if [ ! -s "$bad_file" ]; then
    break
  fi
  if [ "$pass" = 2 ]; then
    echo "FATAL: $(wc -l < "$bad_file") granules still invalid after re-fetch; see $bad_file" >&2
    exit 1
  fi
  while read -r key; do
    line="$(grep -P "^\Q$key\E\t" "$INVENTORY")"
    rm -f "$DOWNLOAD_DIR/${key##*/}"
    fetch "$key" "$(cut -f2 <<<"$line")" "$(cut -f3 <<<"$line")"
  done < "$bad_file"
done
rm -f "$bad_file"
echo "[$(date -Is)] download done dataset=$DATASET_ID granules=$count bytes=$total"
