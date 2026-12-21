#!/usr/bin/env bash
# Fetch, by HTTP byte range, only the CDF structures and variable records the
# build needs from 33 pinned IMAGE RPI K0 day files (im_k0_rpi, 2000-2005) on
# the anonymous NASA HDRL S3 mirror of SPDF/CDAWeb:
#   header (CDR/GDR/zVDRs) -> VXR tree -> VVRs of Epoch, NumFreqs, NumRanges,
#   Frequency, Range and Amplitude.
# Python (scripts/rpi_k0.py plan) walks whatever is already local and prints
# a curl config for the ranges still missing; curl fetches them; repeat until
# the walk is complete. Azimuth, Zenith, DopplerNumber and the other ~75% of
# each file are never fetched. Re-runs resume (complete segments are kept).
# Every day is then strictly decoded (scripts/rpi_k0.py validate).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="spdf_image_rpi_k0_plasmagram_echo_amplitude_u8"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
BUCKET="https://gov-nasa-hdrl-data1.s3.amazonaws.com"
UA="openzl-public-datasets-image-rpi-download/1.0"
SOURCES="$RECIPE_DIR/sources.tsv"
EXPECTED_DAYS=33
MAX_ITER=40

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

days="$(awk -F'\t' 'NR>1' "$SOURCES" | wc -l)"
[[ "$days" = "$EXPECTED_DAYS" ]] || { echo "sources.tsv has $days days, expected $EXPECTED_DAYS" >&2; exit 1; }

# Liveness: one-byte range GET on the first pinned object.
first_key="$(awk -F'\t' 'NR==2{print $2}' "$SOURCES")"
curl --globoff -fsSL --max-time 60 --retry 3 -r 0-0 -o /dev/null "$BUCKET/$first_key"

plan() {
  python3 -I -B "$RECIPE_DIR/scripts/rpi_k0.py" plan --repo-root "$REPO_ROOT" \
    --data-dir "$DATA_DIR" --sources "$SOURCES" --day "$1"
}

while IFS=$'\t' read -r day key size etag last_modified records; do
  [[ "$day" != "date" ]] || continue
  # Pinned object must still exist with the pinned size and ETag.
  head_out="$(curl --globoff -fsSI --max-time 60 --retry 5 --retry-delay 3 "$BUCKET/$key" | tr -d '\r')"
  remote_size="$(printf '%s\n' "$head_out" | awk 'tolower($1)=="content-length:"{print $2}')"
  remote_etag="$(printf '%s\n' "$head_out" | awk 'tolower($1)=="etag:"{print $2}' | tr -d '"')"
  if [[ "$remote_size" != "$size" || "$remote_etag" != "$etag" ]]; then
    echo "pinned object changed: $key size=$remote_size/$size etag=$remote_etag/$etag" >&2
    exit 1
  fi
  cfg="$DOWNLOAD_DIR/$day/fetch.cfg"
  mkdir -p "$DOWNLOAD_DIR/$day"
  iter=0
  fails=0
  while :; do
    plan "$day" > "$cfg"
    [[ -s "$cfg" ]] || break
    iter=$((iter + 1))
    if (( iter > MAX_ITER )); then
      echo "$day: range plan did not converge after $MAX_ITER rounds" >&2; exit 1
    fi
    if curl --globoff --fail --silent --show-error --location \
         --retry 8 --retry-delay 3 --retry-all-errors \
         --connect-timeout 30 --max-time 600 --speed-limit 1024 --speed-time 120 \
         --user-agent "$UA" --parallel --parallel-max 8 -K "$cfg"; then
      fails=0
    else
      fails=$((fails + 1))
      echo "[$(date -Is)] $day: curl batch failed (attempt $fails), re-planning"
      (( fails < 5 )) || { echo "$day: repeated curl failures" >&2; exit 1; }
      sleep 10
    fi
  done
  rm -f "$cfg"
  echo "[$(date -Is)] $day complete rounds=$iter bytes=$(du -sb "$DOWNLOAD_DIR/$day" | cut -f1)"
done < "$SOURCES"

stray="$(find "$DOWNLOAD_DIR" -type f ! -name '*.bin' | head -5)"
[[ -z "$stray" ]] || { echo "stray files in $DOWNLOAD_DIR: $stray" >&2; exit 1; }

# Semantic validation: strict decode of every day (CDF 2.6/2.7 header, types
# and dims, pinned record count, full VXR coverage, every byte outside each
# record's NumFreqs x NumRanges extent equal to the 255 fill code).
python3 -I -B "$RECIPE_DIR/scripts/rpi_k0.py" validate --repo-root "$REPO_ROOT" \
  --data-dir "$DATA_DIR" --sources "$SOURCES"

echo "[$(date -Is)] download done dataset=$DATASET_ID days=$days bytes=$(du -sb "$DOWNLOAD_DIR" | cut -f1)"
