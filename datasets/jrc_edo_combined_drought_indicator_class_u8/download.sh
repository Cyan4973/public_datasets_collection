#!/usr/bin/env bash
# Download the 14 yearly JRC EDO Combined Drought Indicator (CDI) v4.1.0 zips
# for 2012..2025 (48,207,914 bytes) from the Copernicus European Drought
# Observatory data folder ver4-1-1/ (which holds v4.1.0 maps up to 2026-06-21
# and v4.1.1 after; the 2026 zip is excluded, see README.md).
#
# Each zip must match its pinned size, its complete member list (36 dekadal
# cdinx_m_edo_<YYYYMMDD>_t_410_z01.tif + README.txt + copyright.txt) with
# pinned CRC32 / compressed / uncompressed sizes (sources.tsv, resolved from
# the zip central directories by scripts/probe_zips.py), pass a full CRC test,
# carry the CC BY 4.0 copyright.txt, and its 12 selected day-11 maps must
# decode (pure-Python LZW) to valid v4.1.0 final CDI rasters whose sum equals
# the GDAL 32_CHECKSUM_VALUE. Anything else is rejected and the .part file is
# discarded. sha256 of each accepted zip is logged to SHA256SUMS.observed.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="jrc_edo_combined_drought_indicator_class_u8"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
SOURCES="$RECIPE_DIR/sources.tsv"
CHECKER="$RECIPE_DIR/scripts/edo_cdi.py"
BASE="https://drought.emergency.copernicus.eu/data/Drought_Observatories_datasets/EDO_Combined_Drought_Indicator/ver4-1-1"
EXPECTED_ZIPS=14
EXPECTED_BYTES=48207914
UA="openzl-public-datasets-edo-cdi-download/1.0"

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

python3 -I "$CHECKER" selftest

# Zip list (name, size) from the pinned member table.
mapfile -t ZIPS < <(awk -F'\t' 'NR>1 && !seen[$2]++ {print $2"\t"$3}' "$SOURCES")
[[ "${#ZIPS[@]}" = "$EXPECTED_ZIPS" ]] || { echo "sources.tsv lists ${#ZIPS[@]} zips, expected $EXPECTED_ZIPS" >&2; exit 1; }

# Liveness: one-byte range GET on the first zip.
first="${ZIPS[0]%%$'\t'*}"
code="$(curl --globoff --silent --show-error --location --range 0-0 --max-time 60 \
  --retry 5 --retry-delay 5 --user-agent "$UA" --output /dev/null --write-out '%{http_code}' "$BASE/$first")"
[[ "$code" = "206" || "$code" = "200" ]] || { echo "liveness check failed http=$code url=$BASE/$first" >&2; exit 1; }
echo "liveness ok http=$code"

check() { python3 -I "$CHECKER" checkzip "$1" --recipe-dir "$RECIPE_DIR"; }

fetch() {  # name size -> fetch into .part, validate, rename
  local name="$1" size="$2" url="$BASE/$1" target="$DOWNLOAD_DIR/$1"
  local part="$target.part" ok=0 attempt got
  for attempt in 1 2 3 4 5; do
    if [[ -f "$part" ]] && (( $(stat -c %s "$part") > size )); then rm -f "$part"; fi
    if [[ ! -f "$part" || "$(stat -c %s "$part")" -lt "$size" ]]; then
      echo "fetching $url ($size bytes) attempt=$attempt"
      curl --globoff --fail --silent --show-error --location -C - \
        --retry 10 --retry-delay 5 --retry-all-errors \
        --speed-limit 1024 --speed-time 120 --max-filesize 20000000 \
        --user-agent "$UA" --output "$part" "$url" \
        || { echo "curl failed attempt=$attempt url=$url" >&2; sleep 5; continue; }
    fi
    got="$(stat -c %s "$part")"
    if [[ "$got" != "$size" ]]; then
      echo "size mismatch $name got=$got want=$size (upstream drift or partial transfer)" >&2
      rm -f "$part"; continue
    fi
    if ! check "$part"; then
      echo "pinned member table / decode check failed for $name (upstream drift?)" >&2
      rm -f "$part"; continue
    fi
    mv "$part" "$target"
    ok=1
    break
  done
  (( ok == 1 )) || { echo "giving up on $name" >&2; exit 1; }
}

count=0
bytes=0
fetched=0
: > "$DOWNLOAD_DIR/SHA256SUMS.observed.tmp"
for entry in "${ZIPS[@]}"; do
  name="${entry%%$'\t'*}"
  size="${entry##*$'\t'}"
  target="$DOWNLOAD_DIR/$name"
  if [[ -f "$target" && "$(stat -c %s "$target")" = "$size" ]] && check "$target" >/dev/null; then
    echo "already present and valid: $name"
  else
    rm -f "$target"
    fetch "$name" "$size"
    fetched=$((fetched + 1))
  fi
  sha="$(sha256sum "$target" | awk '{print $1}')"
  printf '%s  %s\n' "$sha" "$name" >> "$DOWNLOAD_DIR/SHA256SUMS.observed.tmp"
  count=$((count + 1))
  bytes=$((bytes + size))
  echo "ok $name size=$size sha256=$sha"
done
mv "$DOWNLOAD_DIR/SHA256SUMS.observed.tmp" "$DOWNLOAD_DIR/SHA256SUMS.observed"

[[ "$count" = "$EXPECTED_ZIPS" ]] || { echo "unexpected zip count $count (want $EXPECTED_ZIPS)" >&2; exit 1; }
[[ "$bytes" = "$EXPECTED_BYTES" ]] || { echo "unexpected byte total $bytes (want $EXPECTED_BYTES)" >&2; exit 1; }
stray="$(find "$DOWNLOAD_DIR" -type f ! -name 'cdinx_m_edo_*_t.zip' ! -name 'SHA256SUMS.observed' | wc -l)"
[[ "$stray" = "0" ]] || { echo "unexpected extra files in $DOWNLOAD_DIR" >&2; exit 1; }
echo "[$(date -Is)] download done dataset=$DATASET_ID zips=$count bytes=$bytes fetched_this_run=$fetched"
