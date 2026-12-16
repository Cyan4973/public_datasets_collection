#!/usr/bin/env bash
# Download the pinned 2022 NDBC historical swdir (alpha1) station-year files.
# Only the files listed in scripts/pinned_files_2022.tsv are fetched.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="noaa_ndbc_swdir_wave_direction_alpha1_u16"
BASE_URL="${NDBC_SWDIR_BASE_URL:-https://www.ndbc.noaa.gov/data/historical/swdir}"
PINNED="$RECIPE_DIR/scripts/pinned_files_2022.tsv"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
UA="openzl-public-datasets-ndbc-swdir/1.0"

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID base=$BASE_URL"

# Liveness check (one-byte range GET).
curl -fsSL --max-time 60 -r 0-0 -o /dev/null --user-agent "$UA" "$BASE_URL/46026d2022.txt.gz" \
  || { echo "FATAL: NDBC swdir archive not reachable" >&2; exit 1; }

n_files=0
total_bytes=0
sums_tmp="$DOWNLOAD_DIR/SHA256SUMS.tmp"
: > "$sums_tmp"
while IFS=$'\t' read -r fname size lastmod sha; do
  [ "$fname" = "file" ] && continue
  [ -z "$fname" ] && continue
  if ! [[ "$fname" =~ ^[0-9a-z]{5}d2022\.txt\.gz$ ]]; then
    echo "FATAL: unexpected pinned file name $fname" >&2; exit 1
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
  # Semantic check: first line must be the NDBC spectral header, second a 2022 data row.
  head2="$( (gzip -dc "$out" || true) | head -n 2)"
  hdr="$(printf '%s\n' "$head2" | sed -n 1p)"
  row="$(printf '%s\n' "$head2" | sed -n 2p)"
  if ! [[ "$hdr" =~ ^\#YY\ +MM\ +DD\ +hh\ +mm\ +\.0[0-9]+ ]]; then
    echo "FATAL: $fname does not start with an NDBC swdir frequency header: ${hdr:0:80}" >&2
    rm -f "$out"; exit 1
  fi
  if ! [[ "$row" =~ ^2022\ [0-9]{2}\ [0-9]{2}\ [0-9]{2}\ [0-9]{2}\ + ]]; then
    echo "FATAL: $fname first data row is not a 2022 record: ${row:0:80}" >&2
    rm -f "$out"; exit 1
  fi
  actual_sha="$(sha256sum "$out" | cut -d' ' -f1)"
  if [ -n "$sha" ] && [ "$sha" != "$actual_sha" ]; then
    echo "FATAL: sha256 mismatch $fname expected=$sha got=$actual_sha" >&2
    rm -f "$out"; exit 1
  fi
  printf '%s  %s\n' "$actual_sha" "$fname" >> "$sums_tmp"
  n_files=$((n_files + 1))
  total_bytes=$((total_bytes + got))
done < "$PINNED"
mv "$sums_tmp" "$DOWNLOAD_DIR/SHA256SUMS"

if [ "$n_files" -ne 102 ]; then
  echo "FATAL: expected 102 pinned files, got $n_files" >&2; exit 1
fi
echo "files=$n_files bytes=$total_bytes sha256sums=$DOWNLOAD_DIR/SHA256SUMS"
echo "[$(date -Is)] download done dataset=$DATASET_ID"
