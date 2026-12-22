#!/usr/bin/env bash
# Fetch the 22 pinned Météo-France SIM2 annual files (QUOT_SIM2_<year>.csv.gz,
# every 3rd complete year 1959..2022) listed in sources.tsv from the anonymous
# OVH S3 bucket behind data.gouv.fr. Each file is fetched resumably into a
# .part file, then validated: exact size, S3 ETag (single-part MD5 or
# multipart MD5), gzip magic and the exact 29-column SIM2 header. Invalid
# files are deleted and refetched; a pin mismatch after retries is fatal
# (upstream republished the file -> re-pin sources.tsv).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="meteofrance_sim2_daily_soil_wetness_index_milli_u16"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
BUCKET="https://meteofrance.s3.sbg.io.cloud.ovh.net"
UA="openzl-public-datasets-meteofrance-sim2-download/1.0"
EXPECTED_FILES=22
EXPECTED_BYTES=3045997056

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

SOURCES="$RECIPE_DIR/sources.tsv"
nrows=$(awk 'NR>1 && NF' "$SOURCES" | wc -l)
[[ "$nrows" = "$EXPECTED_FILES" ]] || { echo "sources.tsv has $nrows rows, expected $EXPECTED_FILES" >&2; exit 1; }
sum_bytes=$(awk -F'\t' 'NR>1{s+=$3} END{printf "%d", s}' "$SOURCES")
[[ "$sum_bytes" = "$EXPECTED_BYTES" ]] || { echo "sources.tsv bytes $sum_bytes, expected $EXPECTED_BYTES" >&2; exit 1; }

# Liveness check on the first pinned object (one-byte range GET).
first_key=$(awk -F'\t' 'NR==2{print $2}' "$SOURCES")
curl --globoff --fail --silent --show-error --location --max-time 60 \
  --range 0-0 --output /dev/null --user-agent "$UA" "$BUCKET/$first_key"

fetch_one() {
  local key="$1" size="$2" out="$3"
  local part="$out.part"
  if [[ -f "$part" ]]; then
    local have; have=$(stat -c %s "$part")
    if (( have > size )); then echo "oversized partial $part ($have > $size); restarting"; rm -f "$part"; fi
  fi
  if [[ ! -f "$part" || $(stat -c %s "$part") -lt $size ]]; then
    curl --globoff --fail --location --silent --show-error \
      --continue-at - --retry 10 --retry-delay 5 --retry-all-errors \
      --connect-timeout 30 --speed-limit 1024 --speed-time 120 \
      --user-agent "$UA" --output "$part" "$BUCKET/$key" \
      || { echo "curl failed for $key (partial kept for resume)"; return 0; }
  fi
  if [[ $(stat -c %s "$part") -eq $size ]]; then
    mv -f "$part" "$out"
  else
    echo "size mismatch for $part: $(stat -c %s "$part") != $size; discarding"
    rm -f "$part"
  fi
}

MISSING="$DOWNLOAD_DIR/missing.txt"
for pass in 1 2 3 4; do
  python3 -I "$RECIPE_DIR/scripts/sim2_swi.py" check --sources "$SOURCES" \
    --download-dir "$DOWNLOAD_DIR" --missing-out "$MISSING"
  nmiss=$(wc -l < "$MISSING")
  [[ "$nmiss" -gt 0 ]] || break
  echo "pass=$pass fetching $nmiss files"
  while read -r year; do
    key=$(awk -F'\t' -v y="$year" 'NR>1 && $1==y {print $2}' "$SOURCES")
    size=$(awk -F'\t' -v y="$year" 'NR>1 && $1==y {print $3}' "$SOURCES")
    echo "[$(date -Is)] fetch year=$year key=$key size=$size"
    fetch_one "$key" "$size" "$DOWNLOAD_DIR/QUOT_SIM2_${year}.csv.gz"
  done < "$MISSING"
done

python3 -I "$RECIPE_DIR/scripts/sim2_swi.py" check --sources "$SOURCES" \
  --download-dir "$DOWNLOAD_DIR" --missing-out "$MISSING"
nmiss=$(wc -l < "$MISSING")
[[ "$nmiss" = 0 ]] || { echo "$nmiss files still missing or invalid after retries: $(tr '\n' ' ' < "$MISSING")" >&2; exit 1; }
actual=$(find "$DOWNLOAD_DIR" -maxdepth 1 -name 'QUOT_SIM2_*.csv.gz' -printf '%s\n' | awk '{s+=$1} END{printf "%d", s}')
[[ "$actual" = "$EXPECTED_BYTES" ]] || { echo "local bytes $actual, expected $EXPECTED_BYTES (stray files?)" >&2; exit 1; }
rm -f "$MISSING"
echo "[$(date -Is)] download done dataset=$DATASET_ID files=$EXPECTED_FILES bytes=$actual"
