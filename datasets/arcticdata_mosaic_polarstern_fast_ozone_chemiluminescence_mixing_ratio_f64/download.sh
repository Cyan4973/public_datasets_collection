#!/usr/bin/env bash
# Fetch, for the hourly MOSAiC RV Polarstern merged 10 Hz files pinned in
# hours.tsv (NSF Arctic Data Center, doi:10.18739/A2NC5SD71, CC0), only
#   - the first 8 KiB (netCDF classic header) and
#   - the contiguous 288,000-byte big-endian float64 block of variable 'o3'
# via explicit HTTP range GETs, plus the package EML (license evidence).
# Every header is re-parsed and must match the pinned size / header length /
# o3 offset and the o3 layout and attributes (double[time=36000], ppb,
# mole_fraction_of_ozone_in_dry_air, NO-O3 chemiluminescence instrument).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="arcticdata_mosaic_polarstern_fast_ozone_chemiluminescence_mixing_ratio_f64"
DL="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
HOURS="$RECIPE_DIR/hours.tsv"
HELPER="$RECIPE_DIR/scripts/o3_tool.py"
BASE="https://arcticdata.io/data/10.18739/A2NC5SD71/merged_10Hz_turb_ship"
EML_URL="https://arcticdata.io/metacat/d1/mn/v2/object/doi%3A10.18739%2FA2NC5SD71"
EML_BYTES=35408
EML_SHA256=188889f1d46e2d2d00383fef3a0acd396c36c12a3d2d230ea537fe104aa868e3
UA="openzl-public-datasets-mosaic-o3/1.0"
HEAD_BYTES=8192
O3_BYTES=288000

mkdir -p "$DL/hours" "$DL/metadata" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

python3 -I "$HELPER" self-test

# --- package EML (license evidence) -------------------------------------------
eml="$DL/metadata/eml_doi_10.18739_A2NC5SD71.xml"
if [ ! -s "$eml" ] || ! printf '%s  %s\n' "$EML_SHA256" "$eml" | sha256sum --check --status; then
  rm -f "$eml.part"
  curl -fsSL --retry 10 --retry-delay 5 --retry-all-errors --speed-limit 1024 --speed-time 120 \
    --connect-timeout 60 --user-agent "$UA" -o "$eml.part" "$EML_URL"
  mv "$eml.part" "$eml"
fi
[ "$(wc -c < "$eml" | tr -d ' ')" = "$EML_BYTES" ] || { echo "FATAL: EML size mismatch" >&2; exit 1; }
printf '%s  %s\n' "$EML_SHA256" "$eml" | sha256sum --check --status || { echo "FATAL: EML sha256 mismatch" >&2; exit 1; }
python3 -I "$HELPER" check-eml --eml "$eml"

# --- exact byte-range fetch ----------------------------------------------------
# fetch_range <url> <begin> <nbytes> <out> ; records the file's total size in <out>.size
# Ranges are small (<= 288 KB), so a failed attempt is simply retried in full;
# HTTP 206 with the exact Content-Range start/end and byte count is required.
fetch_range() {
  local url="$1" begin="$2" nbytes="$3" out="$4"
  local end=$((begin + nbytes - 1))
  if [ -s "$out" ] && [ -s "$out.size" ] && [ "$(wc -c < "$out" | tr -d ' ')" = "$nbytes" ]; then
    return 0
  fi
  rm -f "$out" "$out.size"
  local attempt code total
  for attempt in $(seq 1 10); do
    rm -f "$out.part" "$out.hdr"
    code="$(curl -sS -L --retry 5 --retry-delay 5 --retry-all-errors \
      --speed-limit 1024 --speed-time 120 --connect-timeout 60 \
      --user-agent "$UA" -r "$begin-$end" -D "$out.hdr" -o "$out.part" -w '%{http_code}' "$url")" || true
    if [ "$code" = "206" ] && grep -qiE "^content-range: bytes $begin-$end/[0-9]+" "$out.hdr" \
       && [ "$(wc -c < "$out.part" | tr -d ' ')" = "$nbytes" ]; then
      total="$(grep -iE '^content-range:' "$out.hdr" | tail -1 | sed -E 's#.*/([0-9]+).*#\1#' | tr -d '\r')"
      mv "$out.part" "$out"
      printf '%s\n' "$total" > "$out.size"
      rm -f "$out.hdr"
      return 0
    fi
    echo "attempt=$attempt $(basename "$out") range=$begin-$end http=$code (retrying)" >&2
    sleep $((attempt * 5))
  done
  rm -f "$out.part" "$out.hdr"
  echo "FATAL: could not fetch $url range $begin-$end" >&2
  exit 1
}

# --- per-hour header + o3 block -------------------------------------------------
sums="$DL/download_manifest.tsv"
printf 'file_name\to3_sha256\tvalid\tfill\tnan\n' > "$sums.tmp"
count=0
total=0
while IFS=$'\t' read -r -u 3 file_name file_size header_len o3_begin o3_sha256; do
  [ "$file_name" = "file_name" ] && continue
  stem="${file_name%%_MOSAiC_*}"
  url="$BASE/$file_name"
  fetch_range "$url" 0 "$HEAD_BYTES" "$DL/hours/$stem.head"
  fetch_range "$url" "$o3_begin" "$O3_BYTES" "$DL/hours/$stem.o3"
  for f in "$DL/hours/$stem.head.size" "$DL/hours/$stem.o3.size"; do
    [ "$(cat "$f")" = "$file_size" ] || { echo "FATAL: $file_name size $(cat "$f") != pinned $file_size" >&2; exit 1; }
  done
  python3 -I "$HELPER" check-hour --hours "$HOURS" --downloads "$DL" --file-name "$file_name" \
    --total-size "$file_size" >> "$sums.tmp"
  count=$((count + 1))
  total=$((total + HEAD_BYTES + O3_BYTES))
  [ $((count % 50)) = 0 ] && echo "[$(date -Is)] fetched $count hours"
done 3< "$HOURS"
mv "$sums.tmp" "$sums"

expected="$(($(wc -l < "$HOURS") - 1))"
[ "$count" = "$expected" ] || { echo "FATAL: expected $expected hours, processed $count" >&2; exit 1; }
echo "download_ok hours=$count range_bytes=$total"
echo "[$(date -Is)] download done dataset=$DATASET_ID"
