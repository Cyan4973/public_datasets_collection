#!/usr/bin/env bash
# Download the pinned GeoNet DART tilde monthly CSVs
# (name=water-pressure, method=raw, sensorcode 40/41, January and July months,
# 12 stations NZA-NZL; 80 objects / 80,161,016 bytes; see sources.tsv and
# discover.sh) from the AWS Open Data bucket s3://geonet-open-data over
# anonymous HTTPS, resumably, and validate them: size, MD5 == pinned S3 ETag,
# gzip CRC32/ISIZE, exact CSV header, well-formed rows inside the file month,
# and a seafloor-pressure plausibility test (median value and at least half of
# the values within 15,000..65,000 kPa). Payloads failing any test are deleted
# and the run fails.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in
  /*) DATA_ROOT="$DATA_DIR" ;;
  *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;;
esac
DATASET_ID="geonet_dart_bpr_raw_water_pressure_kpa_f64"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
CSV_DIR="$DOWNLOAD_DIR/csv"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
SOURCES="$RECIPE_DIR/sources.tsv"
BUCKET="https://geonet-open-data.s3-ap-southeast-2.amazonaws.com"
EXPECTED_FILES="${EXPECTED_FILES:-80}"
EXPECTED_BYTES="${EXPECTED_BYTES:-80161016}"
UA="openzl-public-datasets-geonet-dart/1.0"

mkdir -p "$CSV_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

first_url="$(awk -F'\t' 'NR==2{print $8}' "$SOURCES")"
live="$(curl --silent --show-error --location --range 0-0 --max-time 60 \
  --user-agent "$UA" --output /dev/null --write-out '%{http_code}' "$first_url" || true)"
if [ "$live" != "206" ] && [ "$live" != "200" ]; then
  echo "FATAL: liveness check failed for $first_url (HTTP $live)" >&2
  exit 1
fi
echo "liveness=ok http=$live url=$first_url"

file_size() { stat -c %s "$1" 2>/dev/null || echo 0; }

count=0
bytes=0
while IFS=$'\t' read -r station code month key size_bytes etag last_modified url; do
  [ "$station" != "station" ] || continue
  filename="dart.${station}.water-pressure.${code}.raw.nil.kPa.kPa.${month}-01T00:00:00Z.csv.gz"
  expect_key="time-series/tilde/v1/domain=dart/station=${station}/name=water-pressure/sensorcode=${code}/method=raw/aspect=nil/start=${month}-01/${filename}"
  if [ "$key" != "$expect_key" ] || [ "$url" != "$BUCKET/$key" ]; then
    echo "FATAL: unexpected source key/url $key $url" >&2
    exit 1
  fi
  case "$code" in 40|41) ;; *) echo "FATAL: sensorcode $code outside the pinned regime" >&2; exit 1 ;; esac
  if ! [[ "$etag" =~ ^[0-9a-f]{32}$ ]]; then
    echo "FATAL: pinned ETag for $key is not a single-part 32-hex MD5: $etag" >&2
    exit 1
  fi
  target="$CSV_DIR/$filename"
  if [ "${FORCE_DOWNLOAD:-0}" = "1" ]; then
    rm -f "$target" "$target.part"
  fi
  if [ -s "$target" ] && [ "$(file_size "$target")" = "$size_bytes" ]; then
    echo "cache_hit $filename bytes=$size_bytes"
  else
    rm -f "$target"
    part="$target.part"
    if [ "$(file_size "$part")" -gt "$size_bytes" ]; then
      rm -f "$part"
    fi
    attempt=0
    while [ "$(file_size "$part")" -lt "$size_bytes" ]; do
      attempt=$((attempt + 1))
      if [ "$attempt" -gt 12 ]; then
        echo "FATAL: could not complete $key after 12 resumable attempts" >&2
        exit 1
      fi
      echo "fetch $filename bytes=$size_bytes have=$(file_size "$part") attempt=$attempt"
      curl --fail --location --silent --show-error --continue-at - \
        --retry 10 --retry-delay 5 --retry-all-errors --speed-limit 1024 --speed-time 120 \
        --user-agent "$UA" --output "$part" "$url" || sleep $((attempt * 30))
    done
    actual="$(file_size "$part")"
    if [ "$actual" != "$size_bytes" ]; then
      rm -f "$part"
      echo "FATAL: size mismatch $key expected=$size_bytes actual=$actual (object regenerated upstream? rerun discover.sh)" >&2
      exit 1
    fi
    md5="$(md5sum "$part" | awk '{print $1}')"
    if [ "$md5" != "$etag" ]; then
      rm -f "$part"
      echo "FATAL: MD5 $md5 != pinned ETag $etag for $key (object regenerated upstream? rerun discover.sh)" >&2
      exit 1
    fi
    if ! gzip -t "$part" 2>/dev/null; then
      rm -f "$part"
      echo "FATAL: gzip integrity (CRC32/ISIZE) check failed for $key" >&2
      exit 1
    fi
    if ! python3 -I "$RECIPE_DIR/scripts/dart_bpr.py" check-downloads \
        --repo-root "$REPO_ROOT" --data-dir "$DATA_DIR" --sources "$SOURCES" \
        --only "$filename" --path "$part"; then
      rm -f "$part"
      echo "FATAL: semantic validation failed for $key" >&2
      exit 1
    fi
    mv "$part" "$target"
  fi
  count=$((count + 1))
  bytes=$((bytes + size_bytes))
done < "$SOURCES"

if [ "$count" != "$EXPECTED_FILES" ] || [ "$bytes" != "$EXPECTED_BYTES" ]; then
  echo "FATAL: expected $EXPECTED_FILES files / $EXPECTED_BYTES bytes, got $count / $bytes" >&2
  exit 1
fi

echo "[$(date -Is)] download done dataset=$DATASET_ID files=$count bytes=$bytes"
