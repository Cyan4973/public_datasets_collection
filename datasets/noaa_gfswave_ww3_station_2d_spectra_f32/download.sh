#!/usr/bin/env bash
# Download the pinned NOAA GFS-Wave (WAVEWATCH III, GFSv16) station spectral
# point-output files (gfswave.<station>.spec) from the public NODD S3 bucket
# noaa-gfs-bdp-pds. Only the 61 station-cycles listed in
# scripts/pinned_spec_files.tsv are fetched; .bull/.cbull bulletins, GEFS-wave
# members and the 0-180 h (3,645,782-byte) coastal point files are never used.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="noaa_gfswave_ww3_station_2d_spectra_f32"
BASE_URL="${GFS_BDP_BASE_URL:-https://noaa-gfs-bdp-pds.s3.amazonaws.com}"
PINNED="$RECIPE_DIR/scripts/pinned_spec_files.tsv"
EXPECTED_FILES=61
EXPECTED_SIZE=7753730
# sha256 of the first 985 bytes (tag line + 50 frequencies + 36 directions),
# identical for every GFSv16 point file probed 2021-04 .. 2026-12.
HEADER_LEN=985
HEADER_SHA256="fec718980cfcd0e2b106f566fa975a7dae50f5f97bb99af5ce6344c0befcf40f"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
UA="openzl-public-datasets-gfswave/1.0"

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID base=$BASE_URL"

# Liveness check: one-byte range GET on the first pinned object.
curl -fsSL --max-time 60 -r 0-0 -o /dev/null --user-agent "$UA" \
  "$BASE_URL/gfs.20210601/00/wave/station/bulls.t00z/gfswave.41001.spec" \
  || { echo "FATAL: noaa-gfs-bdp-pds bucket not reachable" >&2; exit 1; }

n_files=0
total_bytes=0
sums_tmp="$DOWNLOAD_DIR/SHA256SUMS.tmp"
: > "$sums_tmp"
while IFS=$'\t' read -r idx date cycle station basin size md5; do
  [ "$idx" = "idx" ] && continue
  [ -z "$idx" ] && continue
  if ! [[ "$date" =~ ^20(2[1-5])[01][0-9][0-3][0-9]$ && "$cycle" =~ ^(00|06|12|18)$ && "$station" =~ ^[A-Za-z0-9_]{1,10}$ && "$md5" =~ ^[0-9a-f]{32}$ ]]; then
    echo "FATAL: malformed pinned row idx=$idx" >&2; exit 1
  fi
  if [ "$size" != "$EXPECTED_SIZE" ]; then
    echo "FATAL: pinned size for $station $date $cycle is not $EXPECTED_SIZE" >&2; exit 1
  fi
  key="gfs.$date/$cycle/wave/station/bulls.t${cycle}z/gfswave.$station.spec"
  fname="gfswave.${date}_${cycle}z.${station}.spec"
  out="$DOWNLOAD_DIR/$fname"
  have=0
  if [ -f "$out" ]; then have="$(stat -c %s "$out")"; fi
  if [ "$have" != "$size" ] || [ "${FORCE_DOWNLOAD:-0}" = "1" ]; then
    rm -f "$out"
    [ "${FORCE_DOWNLOAD:-0}" = "1" ] && rm -f "$out.part"
    curl --fail --location --silent --show-error --continue-at - \
      --retry 10 --retry-delay 5 --retry-all-errors \
      --speed-limit 1024 --speed-time 120 \
      --user-agent "$UA" --output "$out.part" "$BASE_URL/$key"
    mv "$out.part" "$out"
  fi
  got="$(stat -c %s "$out")"
  if [ "$got" != "$size" ]; then
    echo "FATAL: size mismatch $fname expected=$size got=$got" >&2
    rm -f "$out"; exit 1
  fi
  actual_md5="$(md5sum "$out" | cut -d' ' -f1)"
  if [ "$actual_md5" != "$md5" ]; then
    echo "FATAL: md5 (S3 single-part ETag) mismatch $fname expected=$md5 got=$actual_md5" >&2
    rm -f "$out"; exit 1
  fi
  # Semantic checks: GFSv16 WW3 spectral header (tag, 50 freq x 36 dir, and the
  # exact frequency/direction tables), first time block at the cycle time and
  # the station line naming the pinned station.
  hsha="$(head -c "$HEADER_LEN" "$out" | sha256sum | cut -d' ' -f1)"
  if [ "$hsha" != "$HEADER_SHA256" ]; then
    echo "FATAL: $fname header/discretization differs from the pinned GFSv16 50x36 header" >&2
    head -n 1 "$out" >&2; rm -f "$out"; exit 1
  fi
  l15="$(sed -n '15p' "$out")"
  l16="$(sed -n '16p' "$out")"
  if [ "$l15" != "$date ${cycle}0000" ]; then
    echo "FATAL: $fname first time block is '$l15', expected '$date ${cycle}0000'" >&2
    rm -f "$out"; exit 1
  fi
  stname="$(printf "'%-10s'" "$station")"
  if [ "${l16:0:12}" != "$stname" ]; then
    echo "FATAL: $fname station line '${l16:0:12}' does not name $station" >&2
    rm -f "$out"; exit 1
  fi
  printf '%s  %s\n' "$(sha256sum "$out" | cut -d' ' -f1)" "$fname" >> "$sums_tmp"
  n_files=$((n_files + 1))
  total_bytes=$((total_bytes + got))
  if [ $((n_files % 10)) -eq 0 ]; then echo "progress files=$n_files bytes=$total_bytes"; fi
done < "$PINNED"
mv "$sums_tmp" "$DOWNLOAD_DIR/SHA256SUMS"

if [ "$n_files" -ne "$EXPECTED_FILES" ]; then
  echo "FATAL: expected $EXPECTED_FILES pinned files, got $n_files" >&2; exit 1
fi
echo "files=$n_files bytes=$total_bytes sha256sums=$DOWNLOAD_DIR/SHA256SUMS"
echo "[$(date -Is)] download done dataset=$DATASET_ID"
