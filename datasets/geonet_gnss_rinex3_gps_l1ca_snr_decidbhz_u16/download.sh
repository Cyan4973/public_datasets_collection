#!/usr/bin/env bash
# Download the pinned GeoNet daily 30-s RINEX 3 observation files
# (<STA>00NZL_R_YYYYDDD0000_01D_30S_MO.rnx.gz for 2019 doy 060, 2020 doy 244,
# 2022 doy 152 and 2024 doy 335; 736 station-days from TRIMBLE NETR9 / ALLOY
# receivers with GPS S1C in DBHZ; see sources.tsv / discover.sh) from the AWS
# Open Data bucket s3://geonet-open-data over anonymous HTTPS, resumably, and
# validate them (size, MD5 = pinned S3 ETag, gzip CRC, RINEX 3 header).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in
  /*) DATA_ROOT="$DATA_DIR" ;;
  *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;;
esac
DATASET_ID="geonet_gnss_rinex3_gps_l1ca_snr_decidbhz_u16"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
OBS_DIR="$DOWNLOAD_DIR/obs"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
SOURCES="$RECIPE_DIR/sources.tsv"
BUCKET="https://geonet-open-data.s3-ap-southeast-2.amazonaws.com"
EXPECTED_FILES="${EXPECTED_FILES:-736}"
EXPECTED_BYTES="${EXPECTED_BYTES:-2436210151}"
UA="openzl-public-datasets-geonet-gnss/1.0"

mkdir -p "$OBS_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

first_url="$(awk -F'\t' 'NR>1 && $16=="keep"{print $17; exit}' "$SOURCES")"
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
# Tab is IFS whitespace (empty fields would collapse), so split on the unit separator.
while IFS=$'\037' read -r year doy station key size_bytes etag last_modified rinex receiver \
    receiver_fw snr_unit g_ntypes s1c_index prefix_n prefix_bad selection url; do
  [ "$year" != "year" ] || continue
  [ "$selection" = "keep" ] || continue
  filename="${station}_R_${year}${doy}0000_01D_30S_MO.rnx.gz"
  if [ "$key" != "gnss/rinex/$year/$doy/$filename" ] || [ "$url" != "$BUCKET/$key" ]; then
    echo "FATAL: unexpected source key/url $key $url" >&2
    exit 1
  fi
  if ! [[ "$etag" =~ ^[0-9a-f]{32}$ ]]; then
    echo "FATAL: pinned ETag for $key is not a single-part 32-hex MD5: $etag" >&2
    exit 1
  fi
  dir="$OBS_DIR/$year/$doy"
  mkdir -p "$dir"
  target="$dir/$filename"
  if [ "${FORCE_DOWNLOAD:-0}" = "1" ]; then
    rm -f "$target" "$target.part"
  fi
  if [ -s "$target" ] && [ "$(file_size "$target")" = "$size_bytes" ]; then
    echo "cache_hit $key bytes=$size_bytes"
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
      echo "fetch $key bytes=$size_bytes have=$(file_size "$part") attempt=$attempt"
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
    line1="$(gzip -dc "$part" 2>/dev/null | head -n 1 || true)"
    case "$line1" in
      "     3.0"?"           OBSERVATION DATA    "*"RINEX VERSION / TYPE"*) ;;
      *) rm -f "$part"; echo "FATAL: $key is not a RINEX 3.0x observation file: $line1" >&2; exit 1 ;;
    esac
    mv "$part" "$target"
  fi
  count=$((count + 1))
  bytes=$((bytes + size_bytes))
done < <(tr '\t' '\037' < "$SOURCES")

if [ "$count" != "$EXPECTED_FILES" ] || [ "$bytes" != "$EXPECTED_BYTES" ]; then
  echo "FATAL: expected $EXPECTED_FILES files / $EXPECTED_BYTES bytes, got $count / $bytes" >&2
  exit 1
fi

# Semantic validation: full RINEX 3 header parse of every file (receiver,
# DBHZ, 30-s interval, file day, GPS S1C at the index recorded in sources.tsv).
python3 -I "$RECIPE_DIR/scripts/build_s1c.py" check-downloads \
  --repo-root "$REPO_ROOT" --data-dir "$DATA_DIR" --sources "$SOURCES"

echo "[$(date -Is)] download done dataset=$DATASET_ID files=$count bytes=$bytes"
