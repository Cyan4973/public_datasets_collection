#!/usr/bin/env bash
# Fetch 36 pinned byte ranges (two whole 300-frame raster rows from each of the
# 18 session1/241028_ptycho 320kx S11G5 scans of EMPIAR-13137) from the
# EMPAD G1 scan_x300_y300.raw files, plus the entry JSON, the EMPIAR FAQ
# licence page, the day and scan directory listings and the 18 acquisition
# XMLs. Each range is 19,968,000 bytes (300 frames x 66,560 B); total about
# 719 MB. The 5.99 GB raw files are never fetched whole.
#
# Range transfers resume by re-requesting only the missing tail of the range
# (curl -C - is NOT combined with -r: curl then drops the range end and
# streams the rest of the file). Every request carries --max-filesize equal to
# the bytes still expected and must answer HTTP 206, so a server that ignores
# the Range header aborts instead of streaming 6 GB. Transfers are
# stall-bounded (--speed-limit/--speed-time), never bounded by --max-time.
# Every range is validated frame by frame (metadata trailer = 90000/300/300/
# frame_index, first-frame SHA-256 pin, finite non-integral detector values,
# bright-field disk present) before it is moved into place.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATASET_ID="empiar_13137_empad_ptychography_diffraction_f32"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
PY="$RECIPE_DIR/scripts/empad_frames.py"
UA="openzl-public-datasets-acquisition/1.0"
ENTRY_URL="https://www.ebi.ac.uk/empiar/api/entry/EMPIAR-13137/"
FAQ_URL="https://www.ebi.ac.uk/empiar/faq"
BASE_URL="https://ftp.ebi.ac.uk/empiar/world_availability/13137/data/session1/241028_ptycho"

mkdir -p "$DOWNLOAD_DIR/raw" "$DOWNLOAD_DIR/xml" "$DOWNLOAD_DIR/listings" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID dir=$DOWNLOAD_DIR"

read -r FRAME_BYTES RAW_SIZE RANGE_BYTES FRAMES < <(python3 -I "$PY" constants)
if [[ "$FRAME_BYTES $RAW_SIZE $RANGE_BYTES $FRAMES" != "66560 5990400000 19968000 300" ]]; then
  echo "ERROR: unexpected layout constants from $PY" >&2
  exit 1
fi

file_size() { stat -c %s "$1" 2>/dev/null || echo 0; }

fetch_small() {
  local url="$1" target="$2"
  curl --fail --silent --show-error --location --retry 5 --retry-delay 3 --retry-all-errors \
    --max-time 300 --max-filesize 5000000 --user-agent "$UA" \
    --output "$target.part" "$url"
  mv "$target.part" "$target"
}

# The EBI autoindex intermittently answers 200 with an empty table; retry
# until the listing contains NEEDLE.
fetch_listing() {
  local url="$1" target="$2" needle="$3" attempt
  for attempt in 1 2 3 4 5 6 7 8; do
    fetch_small "$url" "$target"
    grep -q -- "$needle" "$target" && return 0
    echo "listing $url lacks $needle (attempt $attempt); retrying"
    sleep $((attempt * 5))
  done
  echo "ERROR: listing $url never contained $needle" >&2
  exit 1
}

fetch_small "$ENTRY_URL" "$DOWNLOAD_DIR/empiar_13137_entry.json"
python3 -I "$PY" check-entry "$DOWNLOAD_DIR/empiar_13137_entry.json"
fetch_small "$FAQ_URL" "$DOWNLOAD_DIR/empiar_faq.html"
python3 -I "$PY" check-license "$DOWNLOAD_DIR/empiar_faq.html"
fetch_listing "$BASE_URL/" "$DOWNLOAD_DIR/listing_241028_ptycho.html" '74_320kx_S11G5'
python3 -I "$PY" check-day-listing "$DOWNLOAD_DIR/listing_241028_ptycho.html"

while IFS=$'\t' read -r scan xml_name xml_sha; do
  fetch_listing "$BASE_URL/$scan/" "$DOWNLOAD_DIR/listings/$scan.html" 'href="scan_x300_y300.raw"'
  python3 -I "$PY" check-scan-listing "$DOWNLOAD_DIR/listings/$scan.html" "$scan" "$xml_name"
  fetch_small "$BASE_URL/$scan/$xml_name" "$DOWNLOAD_DIR/xml/$scan.xml"
  python3 -I "$PY" check-xml "$DOWNLOAD_DIR/xml/$scan.xml" "$scan" "$xml_sha"
  size="$(curl --fail --silent --show-error --location --retry 5 --retry-delay 3 --retry-all-errors \
    --max-time 120 --user-agent "$UA" --head "$BASE_URL/$scan/scan_x300_y300.raw" \
    | tr -d '\r' | awk 'tolower($1)=="content-length:"{v=$2} END{print v}')"
  if [[ "$size" != "$RAW_SIZE" ]]; then
    echo "ERROR: $scan/scan_x300_y300.raw is $size bytes, expected $RAW_SIZE" >&2
    exit 1
  fi
  echo "scan ok $scan raw=$size"
done < <(python3 -I "$PY" scans)

# fetch_range URL START LEN TARGET: resumable byte-range download into
# TARGET.part, one sub-range request per attempt for the missing tail.
fetch_range() {
  local url="$1" start="$2" len="$3" target="$4" part="$4.part" chunk="$4.chunk"
  local attempt have from to code rc got
  for attempt in $(seq 1 12); do
    have="$(file_size "$part")"
    if (( have > len )); then
      echo "oversized partial $(basename "$part") ($have > $len); restarting"
      rm -f "$part"
      have=0
    fi
    (( have == len )) && break
    from=$((start + have))
    to=$((start + len - 1))
    echo "get $(basename "$target") bytes=$from-$to attempt=$attempt resume_from=$have"
    rm -f "$chunk"
    rc=0
    code="$(curl --fail --silent --show-error --location --range "$from-$to" \
      --retry 10 --retry-delay 5 --retry-all-errors --speed-limit 1024 --speed-time 120 \
      --max-filesize $((len - have)) --user-agent "$UA" \
      --write-out '%{http_code}' --output "$chunk" "$url")" || rc=$?
    got="$(file_size "$chunk")"
    if [[ "$code" == "206" ]] && (( got <= len - have )); then
      cat "$chunk" >> "$part"
    else
      echo "discarding chunk: http=$code bytes=$got"
    fi
    rm -f "$chunk"
    if (( rc != 0 )); then
      echo "curl exited $rc; pausing before retry"
      sleep $((attempt * 10))
    fi
  done
  if [[ "$(file_size "$part")" != "$len" ]]; then
    echo "ERROR: $(basename "$target") has $(file_size "$part") bytes, expected $len" >&2
    exit 1
  fi
}

count=0
while IFS=$'\t' read -r slot scan _xml_name _xml_sha y start len; do
  count=$((count + 1))
  name="${scan:0:2}_y$(printf '%03d' "$y").raw"
  target="$DOWNLOAD_DIR/raw/$name"
  if (( len != RANGE_BYTES || len % FRAME_BYTES != 0 )); then
    echo "ERROR: slot $slot range length $len is not $RANGE_BYTES (a multiple of $FRAME_BYTES)" >&2
    exit 1
  fi
  if [[ -f "$target" ]]; then
    if python3 -I "$PY" check-range "$target" "$slot" --quick >/dev/null 2>&1; then
      echo "cache_hit slot=$slot $name ($count/36)"
      continue
    fi
    echo "discarding invalid local file $name"
    rm -f "$target"
  fi
  echo "fetch slot=$slot $scan y=$y bytes=$start+$len ($count/36)"
  fetch_range "$BASE_URL/$scan/scan_x300_y300.raw" "$start" "$len" "$target"
  if ! python3 -I "$PY" check-range "$target.part" "$slot"; then
    echo "ERROR: $name failed semantic validation; partial removed" >&2
    rm -f "$target.part"
    exit 1
  fi
  mv "$target.part" "$target"
done < <(python3 -I "$PY" pins)

if (( count != 36 )); then
  echo "ERROR: pin table yielded $count ranges, expected 36" >&2
  exit 1
fi
echo "downloaded bytes: $(du -sb "$DOWNLOAD_DIR" | cut -f1)"
echo "[$(date -Is)] download done dataset=$DATASET_ID"
