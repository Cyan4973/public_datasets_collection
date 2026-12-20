#!/usr/bin/env bash
# Download the 155 pinned hourly raw MiniMPL files (ACTRIS Cloudnet raw files,
# Neumayer Station III, AWI MiniMPL s/n 5081, instrument
# f997d051-867a-43ed-a62f-c713557795c5) listed in sources.tsv: the 12 UTC
# file of the first available day of every week from 2024-01-01 to
# 2026-12-20 (see discover.sh).
#
# 1. One small raw-files API record per pinned uuid
#    (GET /api/raw-files/<uuid>, about 2 KB): filename, date, size, md5,
#    status (uploaded|processed), site neumayer and instrument uuid/pid/serial
#    must equal the pin.  This doubles as the liveness check: the download
#    endpoint ignores HTTP Range (a range GET returns the whole file with
#    status 200), so no range probes and no curl -C - resume are used.
# 2. Each file (<= 1,939,560 bytes) is fetched whole into a fresh .part file
#    and accepted only if its size and md5 match the pin and every profile
#    record decodes with the expected configuration (scripts/minimpl.py
#    check-file); otherwise it is discarded and re-fetched (up to MAX_TRIES
#    times).  Existing verified files are kept, so re-runs resume.
# Anonymous HTTPS only.  Total payload 299,758,998 bytes.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in
  /*) DATA_ROOT="$DATA_DIR" ;;
  *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;;
esac
DATASET_ID="cloudnet_neumayer_minimpl_raw_copol_count_rate_f32"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
API="https://cloudnet.fmi.fi/api"
SOURCES="$RECIPE_DIR/sources.tsv"
PY="$RECIPE_DIR/scripts/minimpl.py"
EXPECTED=155
MAX_TRIES=4
UA="openzl-public-datasets-cloudnet/1.0"

mkdir -p "$DOWNLOAD_DIR/mpl" "$DOWNLOAD_DIR/meta" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

export PYTHONDONTWRITEBYTECODE=1
python3 -I "$PY" selftest

rows="$(tail -n +2 "$SOURCES" | grep -c .)"
if [ "$rows" != "$EXPECTED" ]; then
  echo "FATAL: sources.tsv lists $rows files, expected $EXPECTED" >&2
  exit 1
fi

# 1. Per-file API records, re-fetched every run.
tail -n +2 "$SOURCES" | while IFS=$'\t' read -r _slot _date uuid filename _size _md5; do
  meta="$DOWNLOAD_DIR/meta/${filename%.mpl}.json"
  curl --fail --silent --show-error --location \
    --retry 5 --retry-delay 5 --retry-all-errors --max-time 120 \
    --user-agent "$UA" --output "$meta.part" "$API/raw-files/$uuid"
  mv "$meta.part" "$meta"
  python3 -I "$PY" check-meta --sources "$SOURCES" --meta "$meta"
done
echo "[$(date -Is)] $EXPECTED API records match the pins"

# 2. Whole-file fetches with size + md5 + decode validation.
tail -n +2 "$SOURCES" | while IFS=$'\t' read -r _slot day uuid filename size _md5; do
  out="$DOWNLOAD_DIR/mpl/$filename"
  if [ -f "$out" ]; then
    if python3 -I "$PY" check-file --sources "$SOURCES" --name "$filename" --file "$out"; then
      continue
    fi
    echo "discarding invalid local copy of $filename"
    rm -f "$out"
  fi
  ok=0
  for try in $(seq 1 "$MAX_TRIES"); do
    rm -f "$out.part"
    echo "[$(date -Is)] fetch $filename ($day) try=$try size=$size"
    if curl --fail --silent --show-error --location \
        --retry 3 --retry-delay 10 --retry-all-errors \
        --connect-timeout 30 --speed-limit 1024 --speed-time 120 \
        --user-agent "$UA" --output "$out.part" \
        "$API/download/raw/$uuid/$filename"; then
      if python3 -I "$PY" check-file --sources "$SOURCES" --name "$filename" --file "$out.part"; then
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

count="$(find "$DOWNLOAD_DIR/mpl" -maxdepth 1 -name '*.mpl' | wc -l)"
if [ "$count" != "$EXPECTED" ]; then
  echo "FATAL: expected $EXPECTED files, found $count" >&2
  exit 1
fi
echo "[$(date -Is)] download done dataset=$DATASET_ID files=$count bytes=$(du -sb "$DOWNLOAD_DIR/mpl" | cut -f1)"
