#!/usr/bin/env bash
# Download the pinned IDEAM Munchique IRIS RAW PRECA volumes listed in
# sources.tsv (S3 key, size, ETag MD5, S3 version id) from the public AWS Open
# Data bucket s3-radaresideam. Each object is fetched by version id with
# resumable curl into a .part file, then checked for exact size and MD5 and
# with scripts/sqi_tool.py check: IRIS product/ingest structure ids, task
# PRECA, site munchique, IRIS 9.0, 4 PPI sweeps at 1.5/2.4/3.1/5.1 deg,
# 747 bins of 300 m from 1 km, PRF 665 Hz single-PRF, 36 samples, the
# 12-type data mask, product size = file size, file name = volume start, and
# a full decode of DB_SQI (8-bit, 360 rays per sweep). Only then is the file
# renamed into place.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="aws_ideam_munchique_sigmet_sqi_u8"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
VOL_DIR="$DOWNLOAD_DIR/volumes"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
SOURCES="$RECIPE_DIR/sources.tsv"
TOOL="$RECIPE_DIR/scripts/sqi_tool.py"
UA="openzl-public-datasets-ideam-sqi-download/1.0"
EXPECTED_FILES=103
EXPECTED_BYTES=311095296

mkdir -p "$VOL_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

python3 -I "$RECIPE_DIR/scripts/selftest_iris.py"

# Liveness: one-byte range GET on the first pinned object (by version id).
first_url="$(awk -F'\t' 'NR==2{print $7}' "$SOURCES")"
code="$(curl --globoff --silent --show-error --location --range 0-0 --max-time 60 \
  --retry 5 --retry-delay 5 --retry-all-errors --user-agent "$UA" --output /dev/null \
  --write-out '%{http_code}' "$first_url")" || code="000"
[[ "$code" = "206" || "$code" = "200" ]] || { echo "liveness check failed http=$code url=$first_url" >&2; exit 1; }
echo "liveness ok http=$code"

validate() {  # path key size md5 -> 0 if the local file matches the pin and decodes
  local path="$1" key="$2" size="$3" md5="$4"
  [[ -f "$path" ]] || return 1
  [[ "$(stat -c %s "$path")" = "$size" ]] || { echo "size mismatch key=$key got=$(stat -c %s "$path") want=$size" >&2; return 1; }
  [[ "$(md5sum "$path" | awk '{print $1}')" = "$md5" ]] || { echo "md5 mismatch key=$key" >&2; return 1; }
  python3 -I "$TOOL" check "$path" "$key" >> "$DOWNLOAD_DIR/check.jsonl.tmp" || { echo "IRIS PRECA check failed key=$key" >&2; return 1; }
  return 0
}

: > "$DOWNLOAD_DIR/check.jsonl.tmp"
count=0
bytes=0
fetched=0
while IFS=$'\t' read -r target vstart key size md5 version_id url; do
  [[ "$target" != "target" ]] || continue
  dest="$VOL_DIR/$(basename "$key")"
  if validate "$dest" "$key" "$size" "$md5" 2>/dev/null; then
    :
  else
    rm -f "$dest"
    part="$dest.part"
    ok=0
    for attempt in 1 2 3 4 5; do
      if [[ -f "$part" ]] && (( $(stat -c %s "$part") > size )); then rm -f "$part"; fi
      if [[ ! -f "$part" || "$(stat -c %s "$part")" -lt "$size" ]]; then
        curl --globoff --fail --silent --show-error --location -C - \
          --retry 10 --retry-delay 5 --retry-all-errors \
          --speed-limit 1024 --speed-time 120 --max-filesize 20000000 \
          --user-agent "$UA" --output "$part" "$url" \
          || { echo "curl failed key=$key attempt=$attempt" >&2; sleep 5; continue; }
      fi
      if validate "$part" "$key" "$size" "$md5"; then
        mv "$part" "$dest"
        ok=1
        break
      fi
      echo "invalid payload key=$key attempt=$attempt; discarding partial file" >&2
      rm -f "$part"
    done
    (( ok == 1 )) || { echo "giving up on key=$key" >&2; exit 1; }
    fetched=$((fetched + 1))
  fi
  count=$((count + 1))
  bytes=$((bytes + size))
  if (( count % 20 == 0 )); then echo "progress files=$count bytes=$bytes fetched_this_run=$fetched"; fi
done < "$SOURCES"

[[ "$count" = "$EXPECTED_FILES" ]] || { echo "unexpected file count $count (want $EXPECTED_FILES)" >&2; exit 1; }
[[ "$bytes" = "$EXPECTED_BYTES" ]] || { echo "unexpected byte total $bytes (want $EXPECTED_BYTES)" >&2; exit 1; }
stray="$(find "$VOL_DIR" -type f ! -name 'CEM*.RAW*' | wc -l)"
[[ "$stray" = "0" ]] || { echo "unexpected extra files in $VOL_DIR" >&2; exit 1; }
mv "$DOWNLOAD_DIR/check.jsonl.tmp" "$DOWNLOAD_DIR/check.jsonl"
echo "[$(date -Is)] download done dataset=$DATASET_ID files=$count bytes=$bytes fetched_this_run=$fetched"
