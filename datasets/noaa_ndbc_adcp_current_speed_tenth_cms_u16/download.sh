#!/usr/bin/env bash
# Download every pinned NDBC historical ADCP station-year file (adcp/ folder).
# Only the files listed in scripts/pinned_files_adcp.tsv are fetched; the
# adcp2/ folder (different per-bin QC format) is deliberately not used.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="noaa_ndbc_adcp_current_speed_tenth_cms_u16"
BASE_URL="${NDBC_ADCP_BASE_URL:-https://www.ndbc.noaa.gov/data/historical/adcp}"
PINNED="$RECIPE_DIR/scripts/pinned_files_adcp.tsv"
EXPECTED_FILES=771
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
UA="openzl-public-datasets-ndbc-adcp/1.0"

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID base=$BASE_URL"

# Liveness check (one-byte range GET).
curl -fsSL --max-time 60 -r 0-0 -o /dev/null --user-agent "$UA" "$BASE_URL/41008a2006.txt.gz" \
  || { echo "FATAL: NDBC adcp archive not reachable" >&2; exit 1; }

# Header: optional '#', YY/YYYY MM DD hh/HH [mm], then DEP01 DIR01 SPD01 triplets.
ROW_RE='^(19|20)[0-9]{2}[[:space:]]+[01][0-9][[:space:]]+[0-3][0-9][[:space:]]+[0-2][0-9]([[:space:]]+[0-5][0-9])?[[:space:]]+[0-9.]+[[:space:]]+[0-9.]+[[:space:]]+[0-9.]+'
HDR_RE='^#?YY(YY)?[[:space:]]+MM[[:space:]]+DD[[:space:]]+(hh|HH)([[:space:]]+mm)?[[:space:]]+DEP01[[:space:]]+DIR01[[:space:]]+SPD01'

n_files=0
total_bytes=0
n_headerless=0
n_offyear=0
sums_tmp="$DOWNLOAD_DIR/SHA256SUMS.tmp"
: > "$sums_tmp"
while IFS=$'\t' read -r fname size lastmod sha; do
  [ "$fname" = "file" ] && continue
  [ -z "$fname" ] && continue
  [ "$sha" = "-" ] && sha=""
  if ! [[ "$fname" =~ ^[0-9a-z]{5}a[0-9]{4}\.txt\.gz$ ]]; then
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
  # Semantic check: the first line must be either the NDBC ADCP DEP/DIR/SPD
  # header or (a few archive files ship without a header, e.g. 41036a2008) an
  # NDBC data row "YYYY MM DD hh [mm] DEP DIR SPD ...".  Anything else (HTML
  # error page, other product) is rejected.  Header-less files are kept on
  # disk but are excluded by build.sh/verify.sh with reason "header".
  hdr="$( (gzip -dc "$out" || true) | head -n 1)"
  if [[ "$hdr" =~ $HDR_RE ]]; then
    :
  elif [[ "$hdr" =~ $ROW_RE ]]; then
    echo "WARN: $fname has no header line (first row: ${hdr:0:40}); build will exclude it as 'header'"
    n_headerless=$((n_headerless + 1))
  else
    echo "FATAL: $fname is neither an NDBC ADCP header nor an NDBC data row: ${hdr:0:80}" >&2
    rm -f "$out"; exit 1
  fi
  # Year in the file name should match the first data row (warn only; the
  # build counts off-year rows but does not exclude on them).
  yr="${fname:6:4}"
  row1="$( (gzip -dc "$out" || true) | grep -v -m1 -E '^(#|YY)' || true)"
  if [ -n "$row1" ] && ! [[ "$row1" =~ ^$yr[[:space:]] ]]; then
    echo "WARN: $fname first data row is not a $yr record: ${row1:0:60}"
    n_offyear=$((n_offyear + 1))
  fi
  actual_sha="$(sha256sum "$out" | cut -d' ' -f1)"
  if [ -n "$sha" ] && [ "$sha" != "$actual_sha" ]; then
    echo "FATAL: sha256 mismatch $fname expected=$sha got=$actual_sha" >&2
    rm -f "$out"; exit 1
  fi
  printf '%s  %s\n' "$actual_sha" "$fname" >> "$sums_tmp"
  n_files=$((n_files + 1))
  total_bytes=$((total_bytes + got))
  if [ $((n_files % 50)) -eq 0 ]; then echo "progress files=$n_files bytes=$total_bytes"; fi
done < "$PINNED"
mv "$sums_tmp" "$DOWNLOAD_DIR/SHA256SUMS"

if [ "$n_files" -ne "$EXPECTED_FILES" ]; then
  echo "FATAL: expected $EXPECTED_FILES pinned files, got $n_files" >&2; exit 1
fi
echo "files=$n_files bytes=$total_bytes headerless=$n_headerless offyear_first_row=$n_offyear sha256sums=$DOWNLOAD_DIR/SHA256SUMS"
echo "[$(date -Is)] download done dataset=$DATASET_ID"
