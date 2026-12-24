#!/usr/bin/env bash
# Fetch 20 pinned whole EMPIAR-12646 Gatan K3 motion-corrected, dose-weighted
# micrographs (MRC mode 12, 5760x4092 IEEE binary16, exactly 47,140,864 bytes
# each; 942,817,280 bytes in total) plus the EMPIAR entry record, the EMPIAR FAQ
# licence page and the micrographs/ listing. The other 6,100 micrographs are
# never fetched. Before each payload transfer a 0-1023 range GET must yield the
# pinned header (mode 12, 5760x4092x1, NEXT 0, 'MAP '); transfers resume from
# .part files, are stall-bounded (no hard time limit), and every file is
# validated (size, pinned header and centre-row SHA-256, finite non-degenerate
# binary16 data) before it is moved into place.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATASET_ID="empiar_12646_k3_cryosparc_doseweighted_micrograph_f16"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
PY="$RECIPE_DIR/scripts/k3_micrographs.py"
UA="openzl-public-datasets-acquisition/1.0"
ENTRY_URL="https://www.ebi.ac.uk/empiar/api/entry/EMPIAR-12646/"
FAQ_URL="https://www.ebi.ac.uk/empiar/faq"
LISTING_URL="https://ftp.ebi.ac.uk/empiar/world_availability/12646/data/micrographs/"

mkdir -p "$DOWNLOAD_DIR/mrc" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID dir=$DOWNLOAD_DIR"

read -r FILE_SIZE HEADER_BYTES _PROBE_START _PROBE_BYTES COUNT < <(python3 "$PY" constants)
if [[ "$FILE_SIZE $HEADER_BYTES $COUNT" != "47140864 1024 20" ]]; then
  echo "ERROR: unexpected layout constants from $PY" >&2
  exit 1
fi

file_size() { stat -c %s "$1" 2>/dev/null || echo 0; }

# fetch_small URL TARGET [MAXBYTES]: small metadata file with retries (the EBI
# front end answers intermittent 502/503 and refused connections).
fetch_small() {
  local url="$1" target="$2" max="${3:-5000000}" attempt
  for attempt in 1 2 3 4 5; do
    if curl --fail --silent --show-error --location --retry 10 --retry-delay 5 --retry-all-errors \
      --max-time 600 --max-filesize "$max" --user-agent "$UA" --output "$target.part" "$url"; then
      mv "$target.part" "$target"
      return 0
    fi
    echo "small fetch failed ($url) attempt=$attempt; pausing"
    sleep $((attempt * 15))
  done
  echo "ERROR: could not fetch $url" >&2
  exit 1
}

fetch_small "$ENTRY_URL" "$DOWNLOAD_DIR/empiar_12646_entry.json"
python3 "$PY" check-entry "$DOWNLOAD_DIR/empiar_12646_entry.json"
fetch_small "$FAQ_URL" "$DOWNLOAD_DIR/empiar_faq.html"
python3 "$PY" check-license "$DOWNLOAD_DIR/empiar_faq.html"
fetch_small "$LISTING_URL" "$DOWNLOAD_DIR/micrographs_listing.html" 10000000
python3 "$PY" check-listing "$DOWNLOAD_DIR/micrographs_listing.html"

# header_gate URL NAME: range GET of bytes 0-1023; must equal the pinned,
# mode-12 header before any payload byte is transferred.
header_gate() {
  local url="$1" name="$2" hdr="$DOWNLOAD_DIR/mrc/.$2.header" attempt
  for attempt in 1 2 3 4 5; do
    rm -f "$hdr"
    if curl --fail --silent --show-error --location --range 0-1023 --retry 10 --retry-delay 5 \
      --retry-all-errors --max-time 300 --user-agent "$UA" --output "$hdr" "$url" \
      && [[ "$(file_size "$hdr")" == "$HEADER_BYTES" ]]; then
      break
    fi
    echo "header range for $name failed attempt=$attempt; pausing"
    sleep $((attempt * 15))
  done
  if ! python3 "$PY" check-header "$hdr" "$name"; then
    rm -f "$hdr"
    echo "ERROR: $name header gate failed (not the pinned mode-12 header)" >&2
    exit 1
  fi
  rm -f "$hdr"
}

# fetch_whole URL TARGET: resumable, stall-bounded whole-file download into
# TARGET.part; the result must have the exact pinned size.
fetch_whole() {
  local url="$1" target="$2" part="$2.part" attempt rc have
  for attempt in 1 2 3 4 5 6 7 8 9 10; do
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
  header_gate "$url" "$name"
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
echo "whole-file inventory (slot, name, bytes, sha256):"
python3 "$PY" inventory --download-dir "$DOWNLOAD_DIR"
echo "[$(date -Is)] download done dataset=$DATASET_ID"
