#!/usr/bin/env bash
# Fetch the 53 pinned ERCOT 2018 day-ahead site-level wind forecast HDF5 files
# (every 5th key of the code-point-sorted 264-key listing; see discover.sh and
# sites.tsv) from the public, anonymous arpa-e-perform S3 bucket.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="arpae_perform_ercot_dayahead_wind_quantile_forecasts_f64"
BUCKET_URL="${PERFORM_BUCKET_URL:-https://arpa-e-perform.s3.amazonaws.com}"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
SITES="$RECIPE_DIR/sites.tsv"
EXPECTED_FILES=53
EXPECTED_TOTAL_BYTES=307494530
NAME_RE='^ERCOT/2018/Wind/Forecasts/Day-ahead/Site_level/Site_[A-Za-z0-9_.-]+_wind_day-ahead_fcst_2018\.h5$'
UA="openzl-public-datasets-arpae-perform/1.0"

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

count=0
total=0
while IFS=$'\t' read -r -u 3 index key size md5; do
  [ "$index" = "index" ] && continue
  if ! [[ "$key" =~ $NAME_RE ]]; then
    echo "FATAL: key is not a day-ahead site-level wind forecast file: $key" >&2
    exit 1
  fi
  file="${key##*/}"
  out="$DOWNLOAD_DIR/$file"
  if [ -f "$out" ] && [ "$(stat -c %s "$out")" = "$size" ] && \
     [ "$(md5sum "$out" | cut -d' ' -f1)" = "$md5" ]; then
    echo "cache_hit index=$index file=$file"
  else
    rm -f "$out"
    curl --fail --location --continue-at - \
      --retry 10 --retry-delay 5 --retry-all-errors \
      --speed-limit 1024 --speed-time 120 \
      --silent --show-error --user-agent "$UA" \
      --output "$out.part" "$BUCKET_URL/$key"
    actual="$(stat -c %s "$out.part")"
    if [ "$actual" != "$size" ]; then
      echo "FATAL: size mismatch for $file: expected=$size actual=$actual" >&2
      rm -f "$out.part"
      exit 1
    fi
    got_md5="$(md5sum "$out.part" | cut -d' ' -f1)"
    if [ "$got_md5" != "$md5" ]; then
      echo "FATAL: MD5 mismatch for $file: expected=$md5 actual=$got_md5" >&2
      rm -f "$out.part"
      exit 1
    fi
    if [ "$(head -c 8 "$out.part" | od -An -tx1 | tr -d ' \n')" != "894844460d0a1a0a" ]; then
      echo "FATAL: $file lacks the HDF5 signature" >&2
      rm -f "$out.part"
      exit 1
    fi
    mv "$out.part" "$out"
    echo "downloaded index=$index file=$file bytes=$size md5=$md5"
  fi
  count=$((count + 1))
  total=$((total + size))
done 3< "$SITES"

if [ "$count" != "$EXPECTED_FILES" ] || [ "$total" != "$EXPECTED_TOTAL_BYTES" ]; then
  echo "FATAL: pinned list mismatch: files=$count bytes=$total (expected $EXPECTED_FILES / $EXPECTED_TOTAL_BYTES)" >&2
  exit 1
fi

# Semantic validation: every file must decode to one deflate-only chunk of an
# (8760, 99) little-endian float64 'forecasts' matrix with an hourly 2018
# forecast_time axis.
mapfile -t files < <(awk -F'\t' 'NR>1 {n=split($2, a, "/"); print a[n]}' "$SITES" | sed "s|^|$DOWNLOAD_DIR/|")
python3 -I "$RECIPE_DIR/scripts/perform_h5.py" inspect "${files[@]}"

echo "download_validation=ok files=$count bytes=$total"
echo "[$(date -Is)] download done dataset=$DATASET_ID"
