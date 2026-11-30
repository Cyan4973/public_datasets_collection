#!/usr/bin/env bash
# Download the 12 pinned ICOS ETC CH-Dav raw eddy-covariance daily archives
# (15th of each month of 2025) from the ICOS Carbon Portal.
#
# Access is anonymous. The portal's CC BY 4.0 licence click-through only sets
# the cookie `CpLicenseAcceptedFor=<object id>`, which is sent explicitly here.
# Each object is validated against its live metadata JSON (licence, size,
# SHA-256 'hash'), then by pinned size, SHA-256, ZIP magic and member list.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="icos_chdav_ec_raw_li7200_co2_dry_20hz_f32"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
META_DIR="$DOWNLOAD_DIR/meta"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
RESOURCES="$RECIPE_DIR/scripts/resources.tsv"
TOOL="$RECIPE_DIR/scripts/icos_ec_raw.py"
UA="openzl-public-datasets-icos-chdav-ec-raw/1.0"

mkdir -p "$DOWNLOAD_DIR" "$META_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

sha_ok() {
  printf '%s  %s\n' "$2" "$1" | sha256sum --check --status
}

tail -n +2 "$RESOURCES" | while IFS=$'\t' read -r object_id file_name size_bytes sha256 member_count; do
  [ -n "$object_id" ] || continue
  meta="$META_DIR/$object_id.json"
  if [ ! -s "$meta" ] || [ "${FORCE_DOWNLOAD:-0}" = "1" ]; then
    curl --fail --silent --show-error --location \
      --retry 5 --retry-delay 3 --retry-all-errors --max-time 180 --max-filesize 5000000 \
      --user-agent "$UA" --header "Accept: application/json" \
      --output "$meta.part" "https://meta.icos-cp.eu/objects/$object_id"
    mv "$meta.part" "$meta"
  fi
  python3 -I "$TOOL" check-meta --json "$meta" --object-id "$object_id" \
    --file-name "$file_name" --size "$size_bytes" --sha256 "$sha256"

  target="$DOWNLOAD_DIR/$file_name"
  if [ -f "$target" ] && [ "${FORCE_DOWNLOAD:-0}" != "1" ] \
      && [ "$(stat -c %s "$target")" = "$size_bytes" ] && sha_ok "$target" "$sha256"; then
    echo "cache_hit file=$file_name"
  else
    rm -f "$target"
    part="$target.part"
    if [ "${FORCE_DOWNLOAD:-0}" = "1" ]; then rm -f "$part"; fi
    if [ -f "$part" ] && [ "$(stat -c %s "$part")" -gt "$size_bytes" ]; then
      echo "oversized partial file, restarting: $part"
      rm -f "$part"
    fi
    if [ ! -f "$part" ] || [ "$(stat -c %s "$part")" -lt "$size_bytes" ]; then
      echo "[$(date -Is)] fetch object=$object_id file=$file_name bytes=$size_bytes"
      curl --fail --location --silent --show-error -C - \
        --retry 10 --retry-delay 5 --retry-all-errors \
        --speed-limit 1024 --speed-time 120 \
        --user-agent "$UA" --header "Cookie: CpLicenseAcceptedFor=$object_id" \
        --output "$part" "https://data.icos-cp.eu/objects/$object_id"
    fi
    actual="$(stat -c %s "$part")"
    if [ "$actual" != "$size_bytes" ]; then
      echo "FATAL: $file_name size $actual != pinned $size_bytes" >&2
      exit 1
    fi
    if ! sha_ok "$part" "$sha256"; then
      echo "FATAL: $file_name SHA-256 mismatch; removing partial file" >&2
      rm -f "$part"
      exit 1
    fi
    mv "$part" "$target"
  fi
  python3 -I "$TOOL" check-zip --zip "$target" --file-name "$file_name" --members "$member_count"
  echo "ok file=$file_name object=$object_id sha256=$sha256"
done

count="$(find "$DOWNLOAD_DIR" -maxdepth 1 -name 'CH-Dav_EC_*_L01_F05.zip' | wc -l)"
expected="$(tail -n +2 "$RESOURCES" | grep -c .)"
if [ "$count" != "$expected" ]; then
  echo "FATAL: $count archives present, expected $expected" >&2
  exit 1
fi
echo "[$(date -Is)] download done dataset=$DATASET_ID archives=$count"
