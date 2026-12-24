#!/usr/bin/env bash
# Download the pinned NDBC historical stdmet station-year files (2010-2018,
# NDBC-numbered 5-digit buoy ids) listed in scripts/pinned_files_stdmet.tsv.
# No file from 2019 or later is ever fetched.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="noaa_ndbc_stdmet_dominant_wave_period_centisec_u16"
BASE_URL="${NDBC_STDMET_BASE_URL:-https://www.ndbc.noaa.gov/data/historical/stdmet}"
PINNED="$RECIPE_DIR/scripts/pinned_files_stdmet.tsv"
EXPECTED_FILES=1487
EXPECTED_BYTES=286562875
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
UA="openzl-public-datasets-ndbc-stdmet-dpd/1.0"

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID base=$BASE_URL"

# Liveness check (one-byte range GET).
curl -fsSL --max-time 60 -r 0-0 -o /dev/null --user-agent "$UA" "$BASE_URL/41001h2012.txt.gz" \
  || { echo "FATAL: NDBC stdmet archive not reachable" >&2; exit 1; }

# Semantic check: line 1 must be the NDBC stdmet header naming a DPD column,
# line 2 the units line, line 3 a data row of the file's year (or the last
# record of the previous year, as NDBC files often start at Dec 31 23:xx).
HDR_RE='^#YY[[:space:]]+MM[[:space:]]+DD[[:space:]]+hh[[:space:]]+mm[[:space:]].*[[:space:]]DPD[[:space:]]'
UNITS_RE='^#yr[[:space:]]+mo[[:space:]]+dy[[:space:]]+hr[[:space:]]+mn[[:space:]]'
ROW_RE='^(19|20)[0-9]{2}[[:space:]]+[01][0-9][[:space:]]+[0-3][0-9][[:space:]]+[0-2][0-9][[:space:]]+[0-5][0-9][[:space:]]'

n_files=0
total_bytes=0
sums_tmp="$DOWNLOAD_DIR/SHA256SUMS.tmp"
: > "$sums_tmp"
while IFS=$'\t' read -r fname size lastmod sha; do
  [ "$fname" = "file" ] && continue
  [ -z "$fname" ] && continue
  [ "$sha" = "-" ] && sha=""
  if ! [[ "$fname" =~ ^[0-9]{2}0[0-9]{2}h201[0-8]\.txt\.gz$ ]]; then
    echo "FATAL: unexpected pinned file name $fname (only NDBC-numbered 2010-2018 files allowed)" >&2; exit 1
  fi
  out="$DOWNLOAD_DIR/$fname"
  have=0
  if [ -f "$out" ]; then have="$(stat -c %s "$out")"; fi
  if [ "$have" != "$size" ] || [ "${FORCE_DOWNLOAD:-0}" = "1" ]; then
    rm -f "$out"
    [ "${FORCE_DOWNLOAD:-0}" = "1" ] && rm -f "$out.part"
    curl --fail --location --silent --show-error --continue-at - \
      --retry 10 --retry-delay 5 --retry-all-errors \
      --speed-limit 1024 --speed-time 120 \
      --user-agent "$UA" --output "$out.part" "$BASE_URL/$fname"
    mv "$out.part" "$out"
  fi
  got="$(stat -c %s "$out")"
  if [ "$got" != "$size" ]; then
    echo "FATAL: size mismatch $fname expected=$size got=$got" >&2
    rm -f "$out"; exit 1
  fi
  if ! gzip -t "$out" 2>/dev/null; then
    echo "FATAL: gzip integrity failure $fname" >&2; rm -f "$out"; exit 1
  fi
  head3="$( (gzip -dc "$out" || true) | head -n 3)"
  l1="$(sed -n 1p <<< "$head3")"; l2="$(sed -n 2p <<< "$head3")"; l3="$(sed -n 3p <<< "$head3")"
  if ! [[ "$l1" =~ ^#YY[[:space:]] ]]; then
    echo "FATAL: $fname line 1 is not an NDBC stdmet header: ${l1:0:80}" >&2
    rm -f "$out"; exit 1
  fi
  if ! [[ "$l1" =~ $HDR_RE ]]; then
    echo "WARN: $fname header has no DPD column or an unexpected layout; build will exclude it as 'header': ${l1:0:80}"
  fi
  if ! [[ "$l2" =~ $UNITS_RE ]]; then
    echo "WARN: $fname line 2 is not the NDBC stdmet units line (build will exclude it): ${l2:0:80}"
  fi
  if ! [[ "$l3" =~ $ROW_RE ]]; then
    echo "WARN: $fname line 3 is not an NDBC data row (build re-checks every row): ${l3:0:80}"
  fi
  yr="${fname:6:4}"
  if ! [[ "$l3" =~ ^$yr[[:space:]] || "$l3" =~ ^$((yr - 1))[[:space:]]+12[[:space:]]+31[[:space:]] ]]; then
    echo "WARN: $fname first data row is not a $yr record: ${l3:0:40}"
  fi
  actual_sha="$(sha256sum "$out" | cut -d' ' -f1)"
  if [ -n "$sha" ] && [ "$sha" != "$actual_sha" ]; then
    echo "FATAL: sha256 mismatch $fname expected=$sha got=$actual_sha" >&2
    rm -f "$out"; exit 1
  fi
  printf '%s  %s\n' "$actual_sha" "$fname" >> "$sums_tmp"
  n_files=$((n_files + 1))
  total_bytes=$((total_bytes + got))
  if [ $((n_files % 100)) -eq 0 ]; then echo "progress files=$n_files bytes=$total_bytes"; fi
done < "$PINNED"
mv "$sums_tmp" "$DOWNLOAD_DIR/SHA256SUMS"

if [ "$n_files" -ne "$EXPECTED_FILES" ] || [ "$total_bytes" -ne "$EXPECTED_BYTES" ]; then
  echo "FATAL: expected $EXPECTED_FILES files / $EXPECTED_BYTES bytes, got $n_files / $total_bytes" >&2; exit 1
fi
echo "files=$n_files bytes=$total_bytes sha256sums=$DOWNLOAD_DIR/SHA256SUMS"
echo "[$(date -Is)] download done dataset=$DATASET_ID"
