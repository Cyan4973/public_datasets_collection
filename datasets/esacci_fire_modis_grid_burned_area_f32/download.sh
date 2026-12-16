#!/usr/bin/env bash
# Download, from the public CEDA archive (anonymous HTTPS), for each of the
# 120 pinned ESA Fire_cci MODIS v5.1 grid monthly files (all 12 months of the
# even years 2002-2020):
#   - the first 32 KiB (netCDF-3 header + lat/lon axes), checked against the
#     pinned SHA-256, the pinned full-file size (Content-Range total) and the
#     pinned burned_area begin/vsize;
#   - only the burned_area variable bytes [begin, begin+4,147,200) via HTTP
#     range requests (resumable chunk-append), checked for size, pinned
#     SHA-256 (when pinned) and value semantics (no NaN/inf/negative, enough
#     non-zero cells).
# Plus the dataset 00README licence pointer and the Fire CCI terms PDF
# (pinned SHA-256).  The other 22 layers (~91 MB per file) are never fetched.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in
  /*) DATA_ROOT="$DATA_DIR" ;;
  *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;;
esac
DATASET_ID="esacci_fire_modis_grid_burned_area_f32"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
BASE_URL="https://dap.ceda.ac.uk/neodc/esacci/fire/data/burned_area/MODIS/grid/v5.1"
README_URL="$BASE_URL/00README_catalogue_and_licence.txt"
README_SHA256="19171a779f382b2c0ff28ccecb1456c477bdcfc57e6d3ca60f916d34a20351c7"
TERMS_URL="https://artefacts.ceda.ac.uk/licences/specific_licences/esacci_fire_terms_and_conditions.pdf"
TERMS_SHA256="8b68f6f720488d1f3f37839ba8274b030652f4e38965b07c6f2eb8bdfa2fb8d3"
VSIZE=4147200
MAX_PASSES=6
UA="openzl-public-datasets-esacci-fire/1.0"
PY=(python3 -I -B "$RECIPE_DIR/scripts/firecci.py")

mkdir -p "$DOWNLOAD_DIR/heads" "$DOWNLOAD_DIR/burned_area_be" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

CURL_COMMON=(--fail --silent --show-error --location --retry 10 --retry-delay 5
  --retry-all-errors --connect-timeout 60 --user-agent "$UA")

small_get() {  # small_get URL OUTPUT MAXBYTES SHA256
  rm -f "$2.part"
  curl "${CURL_COMMON[@]}" --max-time 300 --max-filesize "$3" --output "$2.part" "$1"
  got="$(sha256sum "$2.part" | cut -d' ' -f1)"
  if [ "$got" != "$4" ]; then
    echo "FATAL: $1 sha256 $got != pinned $4 (licence text changed; re-review)" >&2
    exit 1
  fi
  mv "$2.part" "$2"
}

# 1. Licence artefacts (small; refetched and re-checked every run).
small_get "$README_URL" "$DOWNLOAD_DIR/00README_catalogue_and_licence.txt" 100000 "$README_SHA256"
small_get "$TERMS_URL" "$DOWNLOAD_DIR/esacci_fire_terms_and_conditions.pdf" 2000000 "$TERMS_SHA256"
grep -q "esacci_fire_terms_and_conditions.pdf" "$DOWNLOAD_DIR/00README_catalogue_and_licence.txt"

# 2. 32 KiB heads (header + axes) of the 120 files.
#    check-heads validates the Content-Range total (= pinned file size) from
#    the dumped response headers, then promotes .part -> .head.
HEADPLAN="$DOWNLOAD_DIR/head_plan.txt"
heads_ok=0
for pass in $(seq 1 "$MAX_PASSES"); do
  "${PY[@]}" plan-heads --downloads "$DOWNLOAD_DIR" --base-url "$BASE_URL" --out "$HEADPLAN"
  echo "[$(date -Is)] head pass=$pass pending=$(wc -l < "$HEADPLAN")"
  while read -r url path; do
    rm -f "$path.part" "$path.hdr"
    curl "${CURL_COMMON[@]}" --max-time 300 --max-filesize 32768 --range 0-32767 \
      --dump-header "$path.hdr" --output "$path.part" "$url" \
      || { echo "curl failed for $url; will retry next pass"; rm -f "$path.part"; }
  done < "$HEADPLAN"
  if "${PY[@]}" check-heads --downloads "$DOWNLOAD_DIR"; then
    heads_ok=1
    break
  fi
  sleep 10
done
rm -f "$HEADPLAN"
[ "$heads_ok" = 1 ] || { echo "FATAL: heads still invalid after $MAX_PASSES passes" >&2; exit 1; }

# 3. burned_area ranges.  Each attempt fetches the still-missing tail of the
#    range into a scratch chunk (curl's own --retry truncates it cleanly),
#    checks that the server answered 206 with exactly the requested
#    Content-Range, then appends the received bytes to the .part file, so a
#    stalled transfer resumes where it stopped.  --max-filesize rejects a
#    server that ignores the Range header and starts sending the whole file.
fetch_range() {  # fetch_range URL START END PART
  local url="$1" start="$2" end="$3" part="$4"
  local chunk="$part.chunk" hdr="$part.chunk.hdr"
  rm -f "$chunk" "$hdr"
  curl "${CURL_COMMON[@]}" --speed-limit 1024 --speed-time 120 \
    --max-filesize "$VSIZE" --range "$start-$end" --dump-header "$hdr" --output "$chunk" "$url" \
    || echo "curl reported a failure for $url ($start-$end); keeping received prefix"
  if [ -s "$chunk" ]; then
    if tr -d '\r' < "$hdr" | grep -qiE "^content-range: bytes $start-$end/[0-9]+$" \
       && tr -d '\r' < "$hdr" | grep -qE '^HTTP/[0-9.]+ 206'; then
      cat "$chunk" >> "$part"
    else
      echo "discarding chunk for $url: response was not 206 bytes $start-$end" >&2
    fi
  fi
  rm -f "$chunk" "$hdr"
}

ranges_ok=0
PLAN="$DOWNLOAD_DIR/range_plan.txt"
for pass in $(seq 1 "$MAX_PASSES"); do
  "${PY[@]}" plan-ranges --downloads "$DOWNLOAD_DIR" --base-url "$BASE_URL" --out "$PLAN"
  pending="$(wc -l < "$PLAN")"
  echo "[$(date -Is)] range pass=$pass pending=$pending"
  while read -r url start end part; do
    fetch_range "$url" "$start" "$end" "$part"
  done < "$PLAN"
  if "${PY[@]}" finalize --downloads "$DOWNLOAD_DIR"; then
    ranges_ok=1
    break
  fi
  sleep 15
done
rm -f "$PLAN"
[ "$ranges_ok" = 1 ] || { echo "FATAL: burned_area ranges still invalid after $MAX_PASSES passes" >&2; exit 1; }

echo "[$(date -Is)] download done dataset=$DATASET_ID"
