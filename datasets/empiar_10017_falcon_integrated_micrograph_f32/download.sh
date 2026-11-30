#!/usr/bin/env bash
# Fetch 14 pinned whole EMPIAR-10017 Falcon II micrographs (MRC mode 2,
# 4096x4096 float32, exactly 67,109,888 bytes each; 939,538,432 bytes in total)
# plus the EMPIAR entry record, the EMPIAR FAQ licence page and the data/
# listing. The 84 .coord files and the other 70 micrographs are never fetched.
# Transfers resume from .part files, are stall-bounded (no hard time limit), and
# every file is validated (size, pinned header and probe SHA-256, MRC header
# geometry, finite non-degenerate float data) before it is moved into place.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATASET_ID="empiar_10017_falcon_integrated_micrograph_f32"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
PY="$RECIPE_DIR/scripts/falcon_micrographs.py"
UA="openzl-public-datasets-acquisition/1.0"
ENTRY_URL="https://www.ebi.ac.uk/empiar/api/entry/EMPIAR-10017/"
FAQ_URL="https://www.ebi.ac.uk/empiar/faq"
LISTING_URL="https://ftp.ebi.ac.uk/empiar/world_availability/10017/data/"

mkdir -p "$DOWNLOAD_DIR/mrc" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID dir=$DOWNLOAD_DIR"

read -r FILE_SIZE HEADER_BYTES _PROBE_START _PROBE_BYTES COUNT < <(python3 "$PY" constants)
if [[ "$FILE_SIZE $HEADER_BYTES $COUNT" != "67109888 1024 14" ]]; then
  echo "ERROR: unexpected layout constants from $PY" >&2
  exit 1
fi

fetch_small() {
  local url="$1" target="$2"
  curl --fail --silent --show-error --location --retry 5 --retry-delay 3 --retry-all-errors \
    --max-time 300 --max-filesize 5000000 --user-agent "$UA" \
    --output "$target.part" "$url"
  mv "$target.part" "$target"
}

file_size() { stat -c %s "$1" 2>/dev/null || echo 0; }

fetch_small "$ENTRY_URL" "$DOWNLOAD_DIR/empiar_10017_entry.json"
python3 "$PY" check-entry "$DOWNLOAD_DIR/empiar_10017_entry.json"
fetch_small "$FAQ_URL" "$DOWNLOAD_DIR/empiar_faq.html"
python3 "$PY" check-license "$DOWNLOAD_DIR/empiar_faq.html"
fetch_small "$LISTING_URL" "$DOWNLOAD_DIR/data_listing.html"
python3 "$PY" check-listing "$DOWNLOAD_DIR/data_listing.html"

# fetch_whole URL TARGET: resumable, stall-bounded whole-file download into
# TARGET.part; the server must report the exact pinned size.
fetch_whole() {
  local url="$1" target="$2" part="$2.part" attempt rc have
  for attempt in 1 2 3 4 5 6 7 8; do
    have="$(file_size "$part")"
    if (( have > FILE_SIZE )); then
      echo "oversized partial $(basename "$part") ($have > $FILE_SIZE); restarting"
      rm -f "$part"
      have=0
    fi
    (( have == FILE_SIZE )) && break
    echo "get $(basename "$target") attempt=$attempt resume_from=$have"
    rc=0
    curl --fail --silent --show-error --location -C - \
      --retry 10 --retry-delay 5 --retry-all-errors --speed-limit 1024 --speed-time 120 \
      --max-filesize "$FILE_SIZE" --user-agent "$UA" --output "$part" "$url" || rc=$?
    if (( rc != 0 )); then
      echo "curl exited $rc; pausing before retry"
      sleep $((attempt * 10))
    fi
  done
  if [[ "$(file_size "$part")" != "$FILE_SIZE" ]]; then
    echo "ERROR: $(basename "$target") has $(file_size "$part") bytes, expected $FILE_SIZE" >&2
    exit 1
  fi
}

count=0
while IFS=$'\t' read -r slot name url; do
  count=$((count + 1))
  target="$DOWNLOAD_DIR/mrc/$name"
  if [[ -f "$target" ]]; then
    if python3 "$PY" check-file "$target" "$name" --quick >/dev/null 2>&1; then
      echo "cache_hit slot=$slot $name ($count/$COUNT)"
      continue
    fi
    echo "discarding invalid local file $name"
    rm -f "$target"
  fi
  echo "fetch slot=$slot $name ($count/$COUNT)"
  fetch_whole "$url" "$target"
  if ! python3 "$PY" check-file "$target.part" "$name"; then
    echo "ERROR: $name failed semantic validation; partial removed" >&2
    rm -f "$target.part"
    exit 1
  fi
  mv "$target.part" "$target"
done < <(python3 "$PY" pins)

if (( count != COUNT )); then
  echo "ERROR: pin table yielded $count micrographs, expected $COUNT" >&2
  exit 1
fi
python3 "$PY" inventory --download-dir "$DOWNLOAD_DIR"
echo "[$(date -Is)] download done dataset=$DATASET_ID"
