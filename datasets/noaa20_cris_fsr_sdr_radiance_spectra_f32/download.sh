#!/usr/bin/env bash
# Download the 40 pinned NOAA-20 CrIS FSR SDR granules (granules.tsv) from the
# NOAA NODD S3 bucket (anonymous HTTPS), validating each one semantically.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="noaa20_cris_fsr_sdr_radiance_spectra_f32"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
BUCKET="https://noaa-nesdis-n20-pds.s3.amazonaws.com"
LICENSE_URL="https://raw.githubusercontent.com/awslabs/open-data-registry/main/datasets/noaa-jpss.yaml"
INVENTORY="$RECIPE_DIR/granules.tsv"
TOOL="$RECIPE_DIR/scripts/cris_sdr.py"

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

# License evidence: the AWS Open Data registry entry for noaa-jpss must still
# list CrIS-FS-SDR and the NODD open-data license statement.
license_file="$DOWNLOAD_DIR/noaa-jpss.yaml"
curl -fsSL --retry 5 --retry-delay 3 --max-time 120 --max-filesize 1000000 \
  -o "$license_file.part" "$LICENSE_URL"
mv "$license_file.part" "$license_file"
grep -q -- "- CrIS-FS-SDR" "$license_file" || { echo "FATAL: registry YAML no longer lists CrIS-FS-SDR" >&2; exit 1; }
grep -q "NOAA data disseminated through NODD are open to the public and can be used as desired" "$license_file" \
  || { echo "FATAL: NODD license statement changed" >&2; exit 1; }
grep -q "arn:aws:s3:::noaa-nesdis-n20-pds" "$license_file" \
  || { echo "FATAL: registry YAML no longer covers noaa-nesdis-n20-pds" >&2; exit 1; }
echo "license_check=ok (NODD open data, attribution requested)"

sha_tmp="$DOWNLOAD_DIR/observed_sha256.tsv.tmp"
: > "$sha_tmp"
total=0
count=0
while IFS=$'\t' read -r key size md5 sha <&3; do
  case "$key" in ''|'#'*) continue ;; esac
  count=$((count + 1))
  name="${key##*/}"
  dest="$DOWNLOAD_DIR/$name"
  check() {
    python3 -I "$TOOL" check-granule --file "$1" --key "$key" --size "$size" --md5 "$md5" \
      --sha256 "$sha" --sha-out "$sha_tmp"
  }
  if [ -f "$dest" ] && [ "${FORCE_DOWNLOAD:-0}" != "1" ]; then
    if check "$dest"; then
      total=$((total + size))
      continue
    fi
    echo "cached $name failed validation; re-downloading"
    rm -f "$dest"
  fi
  ok=0
  for attempt in 1 2; do
    curl -fL -C - --retry 10 --retry-delay 5 --retry-all-errors \
      --speed-limit 1024 --speed-time 120 --max-filesize $((size + 1024)) \
      -sS -o "$dest.part" "$BUCKET/$key" || true
    if [ -f "$dest.part" ] && check "$dest.part"; then
      mv "$dest.part" "$dest"
      ok=1
      break
    fi
    echo "attempt $attempt for $name failed validation; restarting from zero"
    rm -f "$dest.part"
  done
  [ "$ok" = 1 ] || { echo "FATAL: could not obtain a valid $name" >&2; exit 1; }
  total=$((total + size))
  echo "[$count] $name ok (cumulative $total bytes)"
done 3< "$INVENTORY"

[ "$count" = 40 ] || { echo "FATAL: inventory has $count granules, expected 40" >&2; exit 1; }
sort "$sha_tmp" > "$DOWNLOAD_DIR/observed_sha256.tsv"
rm -f "$sha_tmp"
echo "[$(date -Is)] download done dataset=$DATASET_ID granules=$count bytes=$total"
