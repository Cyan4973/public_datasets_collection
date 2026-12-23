#!/usr/bin/env bash
# Fetch, for each of the 13 pinned CTSM 5.4 surface datasets in selection.tsv
# (one file per distinct model grid, NSF NCAR GDEX d651077 THREDDS
# fileServer), the 64 KiB CDF-5 header prefix and the 12 per-month byte ranges
# holding MONTHLY_LAI pft slabs 0-16 (17*ncell*8 bytes at
# lai_begin + m*recsize). Offsets come from each file's own parsed header and
# must equal the pins. All requests are strictly sequential with a pause and
# retry/backoff (the THREDDS server throttles: 429, 504, "max connections");
# every response must be HTTP 206 with the exact Content-Range over the pinned
# file size. Payloads are decoded and checked (finite, plausible LAI range,
# non-constant, zero share <= 0.80, distinct per grid, optional sha256 pins).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="gdex_cesm_ctsm54_surfdata_monthly_lai_f64"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
SELECTION="$RECIPE_DIR/selection.tsv"
HELPER="$RECIPE_DIR/scripts/surfdata_lai.py"
BASE_URL="https://tds.gdex.ucar.edu/thredds/fileServer/files/d651077/cesmdata/inputdata/lnd/clm2/surfdata_esmf/ctsm5.4.0"
CATALOG_URL="https://tds.gdex.ucar.edu/thredds/catalog/files/d651077/cesmdata/inputdata/lnd/clm2/surfdata_esmf/ctsm5.4.0/catalog.xml"
LANDING_URL="https://gdex.ucar.edu/datasets/d651077/"
HEAD_BYTES=65536
PAUSE="${REQUEST_PAUSE:-3}"
UA="openzl-public-datasets-ctsm-surfdata/1.0"
export PYTHONDONTWRITEBYTECODE=1

mkdir -p "$DOWNLOAD_DIR/meta" "$DOWNLOAD_DIR/heads" "$DOWNLOAD_DIR/slabs" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

if [ "${FORCE_DOWNLOAD:-0}" = "1" ]; then
  rm -rf "$DOWNLOAD_DIR/meta" "$DOWNLOAD_DIR/heads" "$DOWNLOAD_DIR/slabs"
  mkdir -p "$DOWNLOAD_DIR/meta" "$DOWNLOAD_DIR/heads" "$DOWNLOAD_DIR/slabs"
fi
rm -f "$DOWNLOAD_DIR/DOWNLOAD_OK"

python3 -I "$HELPER" selftest

# Small metadata GET with a manual retry loop (429/5xx tolerant).
small_get() {  # url output
  local attempt
  for attempt in 1 2 3 4 5 6; do
    rm -f "$2.part"
    if curl --fail --silent --show-error --location \
        --retry 10 --retry-all-errors --retry-delay 20 --connect-timeout 60 --max-time 300 \
        --max-filesize 5000000 --user-agent "$UA" --output "$2.part" "$1"; then
      mv "$2.part" "$2"
      sleep "$PAUSE"
      return 0
    fi
    echo "WARN: GET $1 failed (attempt $attempt)" >&2
    sleep $((30 * attempt))
  done
  echo "FATAL: could not fetch $1" >&2
  return 1
}

# Sequential range GET. Resume by range: a finished range is kept when its
# size is exact and its saved response headers pass the 206/Content-Range
# check. Stall-based abort (--speed-limit/--speed-time), no hard --max-time.
fetch_range() {  # file start end total output
  local url="$BASE_URL/$1" start="$2" end="$3" total="$4" out="$5"
  local want=$((end - start + 1)) attempt got
  if [ -s "$out" ] && [ -s "$out.http" ] && [ "$(wc -c < "$out" | tr -d ' ')" = "$want" ] \
      && python3 -I "$HELPER" check-http --hdr "$out.http" --start "$start" --end "$end" --total "$total"; then
    return 0
  fi
  for attempt in 1 2 3 4 5 6; do
    rm -f "$out.part" "$out.http.part"
    if curl --fail --silent --show-error --location \
        --retry 10 --retry-all-errors --retry-delay 20 --connect-timeout 60 \
        --speed-limit 1024 --speed-time 120 \
        --max-filesize $((want + 4096)) --range "$start-$end" --user-agent "$UA" \
        --dump-header "$out.http.part" --output "$out.part" "$url"; then
      got="$(wc -c < "$out.part" | tr -d ' ')"
      if [ "$got" = "$want" ] && python3 -I "$HELPER" check-http --hdr "$out.http.part" \
          --start "$start" --end "$end" --total "$total"; then
        mv "$out.http.part" "$out.http"
        mv "$out.part" "$out"
        sleep "$PAUSE"
        return 0
      fi
      echo "WARN: $1 range $start-$end returned $got bytes or a bad response (want $want); attempt $attempt" >&2
    else
      echo "WARN: curl failed for $1 range $start-$end; attempt $attempt" >&2
    fi
    sleep $((30 * attempt))
  done
  echo "FATAL: could not fetch $1 range $start-$end" >&2
  return 1
}

# 1. License page and catalog listing.
small_get "$LANDING_URL" "$DOWNLOAD_DIR/meta/gdex_d651077_landing.html"
grep -q 'creativecommons.org/licenses/by/4.0' "$DOWNLOAD_DIR/meta/gdex_d651077_landing.html" \
  || { echo "FATAL: GDEX d651077 landing page no longer shows CC BY 4.0" >&2; exit 1; }
grep -q 'CESM Input Data' "$DOWNLOAD_DIR/meta/gdex_d651077_landing.html" \
  || { echo "FATAL: GDEX d651077 landing page does not name CESM Input Data" >&2; exit 1; }
small_get "$CATALOG_URL" "$DOWNLOAD_DIR/meta/ctsm5.4.0_catalog.xml"
tail -n +2 "$SELECTION" | cut -f4 | while read -r file; do
  grep -qF "name=\"$file\"" "$DOWNLOAD_DIR/meta/ctsm5.4.0_catalog.xml" \
    || { echo "FATAL: $file not listed in the THREDDS catalog" >&2; exit 1; }
done
echo "[$(date -Is)] license and catalog ok"

# 2. Header prefixes.
count=0
while IFS=$'\t' read -r ordinal grid _family file size _rest; do
  [ "$ordinal" = "ordinal" ] && continue
  fetch_range "$file" 0 $((HEAD_BYTES - 1)) "$size" "$DOWNLOAD_DIR/heads/$file.head"
  count=$((count + 1))
  echo "[$(date -Is)] header $count fetched: $grid"
done < "$SELECTION"

# 3. Parse headers, check pins, plan per-month ranges.
python3 -I "$HELPER" check-head --selection "$SELECTION" --download-dir "$DOWNLOAD_DIR" \
  --plan "$DOWNLOAD_DIR/slab_ranges.tsv"

# 4. Per-month MONTHLY_LAI slab ranges (pft 0-16), strictly sequential.
count=0
while IFS=$'\t' read -r file month start end; do
  [ "$file" = "file" ] && continue
  size="$(awk -F'\t' -v f="$file" '$4 == f {print $5}' "$SELECTION")"
  fetch_range "$file" "$start" "$end" "$size" "$DOWNLOAD_DIR/slabs/$file.m$(printf '%02d' "$month").be"
  count=$((count + 1))
  echo "[$(date -Is)] slab $count/156 fetched: $file month $month bytes $start-$end"
done < "$DOWNLOAD_DIR/slab_ranges.tsv"

# 5. Decode and validate every payload.
python3 -I "$HELPER" check-slabs --selection "$SELECTION" --download-dir "$DOWNLOAD_DIR" \
  --report "$DOWNLOAD_DIR/meta/payload_check.tsv"

date -Is > "$DOWNLOAD_DIR/DOWNLOAD_OK"
du -sb "$DOWNLOAD_DIR" | awk '{print "download_bytes=" $1}'
echo "[$(date -Is)] download done dataset=$DATASET_ID"
