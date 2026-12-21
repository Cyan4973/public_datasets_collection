#!/usr/bin/env bash
# Fetch the leading 8 MiB (bytes 0-8388607) of each of the 96 pinned EMPIAR-11113
# raw Timepix3 acquisition files (data/timepix3/*.tpx3, 718-840 MB each), plus the
# EMPIAR entry JSON, the EMPIAR FAQ (CC0 licence sentence) and the directory
# listing. Expected transfer: 96 x 8,388,608 = 805,306,368 bytes of ranges plus
# about 0.8 MB of metadata. The full files (2.7 TB entry) are never fetched.
#
# Each range must be exactly 8,388,608 bytes, its Content-Range total must equal
# the pinned file size, a returned ETag must equal the pinned ETag, and it must
# decode as a TPX3 chunk stream (every chunk starts with 'TPX3', chips 0-3 all
# present, >= 90 % 0xB pixel-hit packets, >= 500,000 hits, non-degenerate ToA
# values) before it is moved into place.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATASET_ID="empiar_11113_timepix3_raw_hit_toa_codes_u16"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
PY="$RECIPE_DIR/scripts/tpx3_toa.py"
UA="openzl-public-datasets-acquisition/1.0"
ENTRY_URL="https://www.ebi.ac.uk/empiar/api/entry/EMPIAR-11113/"
FAQ_URL="https://www.ebi.ac.uk/empiar/faq"
BASE_URL="https://ftp.ebi.ac.uk/empiar/world_availability/11113/data/timepix3"
RANGE_BYTES=8388608

mkdir -p "$DOWNLOAD_DIR/ranges" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID dir=$DOWNLOAD_DIR"

python3 -I "$PY" selftest
N_FILES="$(python3 -I "$PY" count)"

file_size() { stat -c %s "$1" 2>/dev/null || echo 0; }

fetch_small() {
  local url="$1" target="$2" attempt
  for attempt in 1 2 3 4 5 6 7 8; do
    if curl --fail --silent --show-error --location --retry 10 --retry-delay 5 --retry-all-errors \
      --max-time 300 --max-filesize 5000000 --user-agent "$UA" --output "$target.part" "$url"; then
      mv "$target.part" "$target"
      return 0
    fi
    echo "fetch of $url failed (attempt $attempt); pausing"
    sleep $((attempt * 10))
  done
  echo "ERROR: could not fetch $url" >&2
  exit 1
}

# fetch_range URL TARGET FILE_SIZE ETAG: bytes 0..RANGE_BYTES-1 into TARGET.part.
fetch_range() {
  local url="$1" part="$2.part" fsize="$3" fetag="$4" attempt rc total got_etag
  for attempt in 1 2 3 4 5 6 7 8 9 10; do
    rm -f "$part" "$part.hdr"
    rc=0
    curl --fail --silent --show-error --location --retry 10 --retry-delay 5 --retry-all-errors \
      --speed-limit 1024 --speed-time 120 --max-filesize "$RANGE_BYTES" --range "0-$((RANGE_BYTES - 1))" \
      --dump-header "$part.hdr" --user-agent "$UA" --output "$part" "$url" || rc=$?
    if (( rc == 0 )) && [[ "$(file_size "$part")" == "$RANGE_BYTES" ]]; then
      total="$(tr -d '\r' < "$part.hdr" | awk 'tolower($1)=="content-range:"{split($3,a,"/"); v=a[2]} END{print v}')"
      if [[ "$total" != "$fsize" ]]; then
        echo "ERROR: $url reports total size '$total', pinned $fsize" >&2
        exit 1
      fi
      got_etag="$(tr -d '\r' < "$part.hdr" | awk 'tolower($1)=="etag:"{v=$2} END{gsub(/"/,"",v); print v}')"
      if [[ -n "$got_etag" && "$got_etag" != "$fetag" ]]; then
        echo "ERROR: $url ETag '$got_etag' differs from pinned '$fetag' (file replaced?)" >&2
        exit 1
      fi
      rm -f "$part.hdr"
      return 0
    fi
    echo "range of $(basename "$url"): curl rc=$rc size=$(file_size "$part")/$RANGE_BYTES (attempt $attempt); pausing"
    sleep $((attempt * 10))
  done
  echo "ERROR: could not fetch the leading range of $url" >&2
  exit 1
}

fetch_small "$ENTRY_URL" "$DOWNLOAD_DIR/empiar_11113_entry.json"
python3 -I "$PY" check-entry "$DOWNLOAD_DIR/empiar_11113_entry.json"
fetch_small "$FAQ_URL" "$DOWNLOAD_DIR/empiar_faq.html"
python3 -I "$PY" check-license "$DOWNLOAD_DIR/empiar_faq.html"
fetch_small "$BASE_URL/" "$DOWNLOAD_DIR/timepix3_listing.html"
python3 -I "$PY" check-listing "$DOWNLOAD_DIR/timepix3_listing.html"

count=0
while IFS=$'\t' read -r name size etag; do
  count=$((count + 1))
  target="$DOWNLOAD_DIR/ranges/${name%.tpx3}.head"
  if [[ -f "$target" ]] && python3 -I "$PY" check-range "$target" "$name" >/dev/null 2>&1; then
    echo "cache_hit $name ($count/$N_FILES)"
    continue
  fi
  rm -f "$target"
  echo "fetch $name bytes 0-$((RANGE_BYTES - 1)) of $size ($count/$N_FILES)"
  fetch_range "$BASE_URL/$name" "$target" "$size" "$etag"
  if ! python3 -I "$PY" check-range "$target.part" "$name" >/dev/null; then
    echo "ERROR: range of $name failed TPX3 validation; partial removed" >&2
    rm -f "$target.part"
    exit 1
  fi
  mv "$target.part" "$target"
done < <(python3 -I "$PY" pins)

if (( count != N_FILES )); then
  echo "ERROR: processed $count files, expected $N_FILES" >&2
  exit 1
fi
python3 -I "$PY" inventory --download-dir "$DOWNLOAD_DIR"
echo "[$(date -Is)] download done dataset=$DATASET_ID files=$count"
