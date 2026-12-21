#!/usr/bin/env bash
# Download the 18 pinned Beck et al. (2023) Koppen-Geiger 0.1-degree GeoTIFF
# maps (3,852,866 bytes) plus legend.txt (2,409 bytes) from the Hugging Face
# mirror serenia-science/koppen-geiger-classification at the pinned commit
# 7b32837c4a04de5411ff92b5e17e2982056ebf8a (resolve/<sha>/..., never main).
#
# Every map must match its pinned size and LFS SHA-256 (sources.tsv, taken
# from the HF tree API at that commit) and must pass a full layout + LZW
# decode check (3600x1800 uint8 LZW 256x256 tiles, GDAL_NODATA 0, geographic
# grid from (-180, 90) at 0.1 degree, values in 0..30, ocean share in range,
# geographic spot checks). legend.txt must match its pinned SHA-256 and list
# codes 1..30. Anything else is rejected and the .part file is discarded.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="beck2023_koppen_geiger_cmip6_0p1deg_climate_class_u8"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
MAP_DIR="$DOWNLOAD_DIR/maps"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
SOURCES="$RECIPE_DIR/sources.tsv"
CHECKER="$RECIPE_DIR/scripts/koppen.py"
COMMIT="7b32837c4a04de5411ff92b5e17e2982056ebf8a"
BASE="https://huggingface.co/datasets/serenia-science/koppen-geiger-classification/resolve/$COMMIT"
LEGEND_SHA256="9c17d5d42c55a4dc5c4d6a07285ea36ff651daf394e14b73565ccea8fe310599"
LEGEND_SIZE=2409
EXPECTED_FILES=18
EXPECTED_BYTES=3852866
UA="openzl-public-datasets-koppen-download/1.0"

mkdir -p "$MAP_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT commit=$COMMIT"

python3 -I "$CHECKER" selftest

# Liveness: one-byte range GET on the first pinned map.
first_rel="$(awk -F'\t' 'NR==2{print $2}' "$SOURCES")"
code="$(curl --globoff --silent --show-error --location --range 0-0 --max-time 60 \
  --retry 5 --retry-delay 5 --user-agent "$UA" --output /dev/null --write-out '%{http_code}' "$BASE/$first_rel")"
[[ "$code" = "206" || "$code" = "200" ]] || { echo "liveness check failed http=$code url=$BASE/$first_rel" >&2; exit 1; }
echo "liveness ok http=$code"

fetch() {  # url target size sha256 [check] -> fetch into .part, validate, rename
  local url="$1" target="$2" size="$3" sha="$4" check="${5:-}"
  local part="$target.part" ok=0 attempt got
  mkdir -p "$(dirname "$target")"
  for attempt in 1 2 3 4 5; do
    if [[ -f "$part" ]] && (( $(stat -c %s "$part") > size )); then rm -f "$part"; fi
    if [[ ! -f "$part" || "$(stat -c %s "$part")" -lt "$size" ]]; then
      echo "fetching $url ($size bytes) attempt=$attempt"
      curl --globoff --fail --silent --show-error --location -C - \
        --retry 10 --retry-delay 5 --retry-all-errors \
        --speed-limit 1024 --speed-time 120 --max-filesize 10000000 \
        --user-agent "$UA" --output "$part" "$url" \
        || { echo "curl failed attempt=$attempt url=$url" >&2; sleep 5; continue; }
    fi
    got="$(stat -c %s "$part")"
    if [[ "$got" != "$size" ]]; then
      echo "size mismatch $url got=$got want=$size" >&2; rm -f "$part"; continue
    fi
    got="$(sha256sum "$part" | awk '{print $1}')"
    if [[ "$got" != "$sha" ]]; then
      echo "sha256 mismatch $url got=$got want=$sha" >&2; rm -f "$part"; continue
    fi
    if [[ -n "$check" ]] && ! python3 -I "$CHECKER" check "$part"; then
      echo "semantic check failed $url" >&2; rm -f "$part"; continue
    fi
    mv "$part" "$target"
    ok=1
    break
  done
  (( ok == 1 )) || { echo "giving up on $url" >&2; exit 1; }
}

valid_local() {  # target size sha256 [check]
  local target="$1" size="$2" sha="$3" check="${4:-}"
  [[ -f "$target" ]] || return 1
  [[ "$(stat -c %s "$target")" = "$size" ]] || return 1
  [[ "$(sha256sum "$target" | awk '{print $1}')" = "$sha" ]] || return 1
  if [[ -n "$check" ]]; then python3 -I "$CHECKER" check "$target" >/dev/null || return 1; fi
  return 0
}

# Legend (class code table, used by build/verify to confirm codes 1..30).
legend="$DOWNLOAD_DIR/legend.txt"
if valid_local "$legend" "$LEGEND_SIZE" "$LEGEND_SHA256"; then
  echo "already present and valid: legend.txt"
else
  rm -f "$legend"
  fetch "$BASE/legend.txt" "$legend" "$LEGEND_SIZE" "$LEGEND_SHA256"
fi
ncodes="$(grep -cE '^ +[0-9]+: ' "$legend")"
[[ "$ncodes" = "30" ]] || { echo "legend.txt lists $ncodes classes, expected 30" >&2; exit 1; }

count=0
bytes=0
fetched=0
while IFS=$'\t' read -r name rel size sha period scenario climate_input; do
  [[ "$name" != "sample_name" ]] || continue
  target="$MAP_DIR/$rel"
  if valid_local "$target" "$size" "$sha" check; then
    echo "already present and valid: $rel"
  else
    rm -f "$target"
    fetch "$BASE/$rel" "$target" "$size" "$sha" check
    fetched=$((fetched + 1))
  fi
  count=$((count + 1))
  bytes=$((bytes + size))
  echo "ok $name period=$period scenario=$scenario size=$size sha256=$sha"
done < "$SOURCES"

[[ "$count" = "$EXPECTED_FILES" ]] || { echo "unexpected file count $count (want $EXPECTED_FILES)" >&2; exit 1; }
[[ "$bytes" = "$EXPECTED_BYTES" ]] || { echo "unexpected byte total $bytes (want $EXPECTED_BYTES)" >&2; exit 1; }
stray="$(find "$MAP_DIR" -type f ! -name 'koppen_geiger_0p1.tif' | wc -l)"
[[ "$stray" = "0" ]] || { echo "unexpected extra files in $MAP_DIR" >&2; exit 1; }
echo "[$(date -Is)] download done dataset=$DATASET_ID files=$count bytes=$bytes fetched_this_run=$fetched"
