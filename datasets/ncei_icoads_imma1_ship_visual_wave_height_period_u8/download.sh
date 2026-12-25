#!/usr/bin/env bash
# Download the 55 pinned ICOADS R3.0 final-untrim monthly IMMA1 files
# (1968-01 + every 7th month through 1999-07) listed in scripts/pinned_files.tsv.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="ncei_icoads_imma1_ship_visual_wave_height_period_u8"
BASE_URL="https://www.ncei.noaa.gov/data/international-comprehensive-ocean-atmosphere/v3/archive/final-untrim"
PINNED="$RECIPE_DIR/scripts/pinned_files.tsv"
EXPECTED_FILES=55
EXPECTED_BYTES=2410281889
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
UA="openzl-public-datasets-icoads-imma1/1.0"

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID base=$BASE_URL"

# Liveness check (one-byte range GET).
curl -fsSL --max-time 60 -r 0-0 -o /dev/null --user-agent "$UA" "$BASE_URL/IMMA1_R3.1.0_1968-01.gz" \
  || { echo "FATAL: NCEI ICOADS final-untrim archive not reachable" >&2; exit 1; }

n_files=0
total_bytes=0
sums_tmp="$DOWNLOAD_DIR/SHA256SUMS.tmp"
: > "$sums_tmp"
while IFS=$'\t' read -r fname size mtime; do
  [ "$fname" = "file" ] && continue
  [ -z "$fname" ] && continue
  if ! [[ "$fname" =~ ^IMMA1_R3\.1\.0_(19[6-9][0-9])-(0[1-9]|1[0-2])\.gz$ ]]; then
    echo "FATAL: unexpected pinned file name $fname" >&2; exit 1
  fi
  yr="${BASH_REMATCH[1]}"; mo="$((10#${BASH_REMATCH[2]}))"
  out="$DOWNLOAD_DIR/$fname"
  have=0
  if [ -f "$out" ]; then have="$(stat -c %s "$out")"; fi
  if [ "$have" != "$size" ] || [ "${FORCE_DOWNLOAD:-0}" = "1" ]; then
    rm -f "$out"
    [ "${FORCE_DOWNLOAD:-0}" = "1" ] && rm -f "$out.part"
    if [ -f "$out.part" ] && [ "$(stat -c %s "$out.part")" -gt "$size" ]; then rm -f "$out.part"; fi
    echo "fetch $fname ($size bytes)"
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
  # Semantic check: the first decompressed line must be an IMMA record of the
  # file's month: YR (4) + MO (2, blank left-filled), at least the 108-char core,
  # followed by the ICOADS attm 1 header ' 165'.
  l1="$( (gzip -dc "$out" || true) | head -n 1)"
  prefix="$(printf '%04d%2d' "$yr" "$mo")"
  if [ "${l1:0:6}" != "$prefix" ] || [ "${#l1}" -lt 112 ]; then
    echo "FATAL: $fname first line is not an IMMA record of $prefix: ${l1:0:60}" >&2
    rm -f "$out"; exit 1
  fi
  if [ "${l1:108:4}" != " 165" ]; then
    echo "WARN: $fname first record has no ICOADS attachment 1 right after the core (build drops such records): ${l1:100:20}"
  fi
  printf '%s  %s\n' "$(sha256sum "$out" | cut -d' ' -f1)" "$fname" >> "$sums_tmp"
  n_files=$((n_files + 1))
  total_bytes=$((total_bytes + got))
  echo "ok $fname files=$n_files bytes=$total_bytes"
done < "$PINNED"
mv "$sums_tmp" "$DOWNLOAD_DIR/SHA256SUMS"

if [ "$n_files" -ne "$EXPECTED_FILES" ] || [ "$total_bytes" -ne "$EXPECTED_BYTES" ]; then
  echo "FATAL: expected $EXPECTED_FILES files / $EXPECTED_BYTES bytes, got $n_files / $total_bytes" >&2; exit 1
fi
echo "files=$n_files bytes=$total_bytes sha256sums=$DOWNLOAD_DIR/SHA256SUMS"
echo "[$(date -Is)] download done dataset=$DATASET_ID"
