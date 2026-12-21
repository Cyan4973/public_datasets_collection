#!/usr/bin/env bash
# Download the 21 pinned daily raw Vaisala CL51 ceilometer log files (ACTRIS
# Cloudnet raw-files archive) listed in sources.tsv: 7 days each from
# Ny-Alesund (AWI CL51 F0520002), Neumayer III (AWI CL51 F3460002) and
# Chilbolton (UKRI CL51 K0150001); see discover.sh for the selection.
#
# 1. One small raw-files API request per pinned uuid (GET /api/raw-files/<uuid>,
#    a few KB): filename, date, size, md5, status "processed", site id and
#    instrument uuid/serial must equal the pin.  This doubles as the liveness
#    check, because the download endpoint ignores HTTP Range (no range probes,
#    no curl -C -).
# 2. Each file (22.7-42.8 MB) is fetched whole into a fresh .part file and
#    accepted only if its size and md5 match the pin and it decodes to a
#    valid CL51 backscatter matrix (scripts/cl51.py check-file: CRC, SCALE 100,
#    10 m, 1540 gates, <= 10 % dropped messages, non-degenerate); otherwise it
#    is discarded and re-fetched (up to MAX_TRIES times).  Existing verified
#    files are kept.
# Expected: 750,131,403 bytes of raw files plus about 0.1 MB of JSON.
# Anonymous HTTPS only.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in
  /*) DATA_ROOT="$DATA_DIR" ;;
  *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;;
esac
DATASET_ID="cloudnet_cl51_ceilometer_backscatter_codes_i32"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
API="https://cloudnet.fmi.fi/api"
SOURCES="$RECIPE_DIR/sources.tsv"
PY="$RECIPE_DIR/scripts/cl51.py"
EXPECTED=21
MAX_TRIES=4
UA="openzl-public-datasets-cloudnet/1.0"

mkdir -p "$DOWNLOAD_DIR/raw" "$DOWNLOAD_DIR/meta" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

export PYTHONDONTWRITEBYTECODE=1
python3 -I "$PY" selftest

rows="$(tail -n +2 "$SOURCES" | wc -l)"
if [ "$rows" != "$EXPECTED" ]; then
  echo "FATAL: sources.tsv lists $rows files, expected $EXPECTED" >&2
  exit 1
fi

# 1. Per-file API records, re-fetched every run.
tail -n +2 "$SOURCES" | while IFS=$'\t' read -r _site _nom _date uuid filename _size _md5; do
  meta="$DOWNLOAD_DIR/meta/${filename}.json"
  curl --fail --silent --show-error --location \
    --retry 5 --retry-delay 5 --retry-all-errors --max-time 120 \
    --user-agent "$UA" --output "$meta.part" "$API/raw-files/$uuid"
  mv "$meta.part" "$meta"
  python3 -I "$PY" check-meta --sources "$SOURCES" --meta "$meta"
done

# 2. Whole-file fetches with size + md5 + decode validation.
tail -n +2 "$SOURCES" | while IFS=$'\t' read -r site _nom day uuid filename size _md5; do
  out="$DOWNLOAD_DIR/raw/$filename"
  if [ -f "$out" ]; then
    if python3 -I "$PY" check-file --sources "$SOURCES" --filename "$filename" --file "$out"; then
      continue
    fi
    echo "discarding invalid local copy of $filename"
    rm -f "$out"
  fi
  ok=0
  for try in $(seq 1 "$MAX_TRIES"); do
    rm -f "$out.part"
    echo "[$(date -Is)] fetch $site $day $filename try=$try size=$size"
    if curl --fail --silent --show-error --location \
        --retry 3 --retry-delay 10 --retry-all-errors \
        --connect-timeout 30 --speed-limit 1024 --speed-time 120 \
        --user-agent "$UA" --output "$out.part" \
        "$API/download/raw/$uuid/$filename"; then
      if python3 -I "$PY" check-file --sources "$SOURCES" --filename "$filename" --file "$out.part"; then
        mv "$out.part" "$out"
        ok=1
        break
      fi
    fi
    echo "attempt $try for $filename failed; retrying"
    sleep 10
  done
  rm -f "$out.part"
  if [ "$ok" != "1" ]; then
    echo "FATAL: could not obtain a valid copy of $filename after $MAX_TRIES tries" >&2
    exit 1
  fi
done

count="$(find "$DOWNLOAD_DIR/raw" -maxdepth 1 -type f ! -name '*.part' | wc -l)"
if [ "$count" != "$EXPECTED" ]; then
  echo "FATAL: expected $EXPECTED files, found $count" >&2
  exit 1
fi
echo "[$(date -Is)] download done dataset=$DATASET_ID files=$count bytes=$(du -sb "$DOWNLOAD_DIR" | cut -f1)"
