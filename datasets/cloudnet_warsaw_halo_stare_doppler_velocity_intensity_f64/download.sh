#!/usr/bin/env bash
# Download the 24 pinned raw HALO Photonics StreamLine vertical-stare files of
# the University of Warsaw Doppler lidar (ACTRIS Cloudnet site warsaw,
# instrument c8231fca-052b-4baa-a5e1-4963fb609801, serial 0821-213) listed in
# sources.tsv: the 12 UTC Stare_213_YYYYMMDD_HH.hpl file on the 1st and 15th
# of every month of 2024 (two documented substitutions; see discover.sh).
#
# 1. One small raw-files API request per pinned uuid
#    (GET /api/raw-files/<uuid>, about 2 KB): filename, date, size, md5,
#    status "processed", site warsaw and instrument uuid/pid/serial must equal
#    the pin (scripts/halo.py check-meta).  This is also the liveness check:
#    the download endpoint ignores HTTP Range and always answers 200 with the
#    whole file, so no range probe is possible.
# 2. Each file (48.4-50.1 MB) is fetched into a .part file with stall-based
#    limits (no --max-time).  A leftover .part is first offered to curl -C -;
#    because the server ignores Range, curl refuses to append to a 200 reply
#    (exit 33), and any failed resume deletes the .part and restarts the
#    fetch from byte 0, so a partial file is never appended to a full body.
#    A file is accepted only if its size and md5 match the pin and it decodes
#    completely (header pins 'Scan type: Stare', 333 gates of 30.0 m,
#    10 points/gate, 10000 pulses/ray, 'Resolution (m/s): 0.0382', every
#    velocity on the 0.0382 m/s lattice, gate indices 0..332 on every ray,
#    >= 3000 complete rays; scripts/halo.py check-file).  Otherwise it is
#    discarded and re-fetched, up to MAX_TRIES times.  Verified files are kept
#    across runs.
# Anonymous HTTPS only.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in
  /*) DATA_ROOT="$DATA_DIR" ;;
  *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;;
esac
DATASET_ID="cloudnet_warsaw_halo_stare_doppler_velocity_intensity_f64"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
API="https://cloudnet.fmi.fi/api"
SOURCES="$RECIPE_DIR/sources.tsv"
PY="$RECIPE_DIR/scripts/halo.py"
EXPECTED=24
MAX_TRIES=4
UA="openzl-public-datasets-cloudnet/1.0"

mkdir -p "$DOWNLOAD_DIR/hpl" "$DOWNLOAD_DIR/meta" "$LOG_DIR"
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
tail -n +2 "$SOURCES" | while IFS=$'\t' read -r _slot _date _hour uuid filename _size _md5; do
  meta="$DOWNLOAD_DIR/meta/${filename%.hpl}.json"
  curl --fail --silent --show-error --location \
    --retry 5 --retry-delay 5 --retry-all-errors --max-time 120 \
    --user-agent "$UA" --output "$meta.part" "$API/raw-files/$uuid"
  mv "$meta.part" "$meta"
  python3 -I "$PY" check-meta --sources "$SOURCES" --meta "$meta"
done

fetch() {  # fetch <url> <out.part>
  curl --fail --silent --show-error --location \
    --retry 10 --retry-delay 5 --retry-all-errors \
    --connect-timeout 30 --speed-limit 1024 --speed-time 120 \
    --user-agent "$UA" "$@"
}

# 2. Whole-file fetches with size + md5 + decode validation.
tail -n +2 "$SOURCES" | while IFS=$'\t' read -r _slot day hour uuid filename size _md5; do
  out="$DOWNLOAD_DIR/hpl/$filename"
  url="$API/download/raw/$uuid/$filename"
  if [ -f "$out" ]; then
    if python3 -I "$PY" check-file --sources "$SOURCES" --filename "$filename" --file "$out"; then
      continue
    fi
    echo "discarding invalid local copy of $filename"
    rm -f "$out"
  fi
  ok=0
  for try in $(seq 1 "$MAX_TRIES"); do
    echo "[$(date -Is)] fetch $filename ($day ${hour}h) try=$try size=$size"
    got=0
    if [ -s "$out.part" ]; then
      echo "  resuming $(stat -c %s "$out.part") bytes with -C -"
      if fetch -C - --output "$out.part" "$url"; then
        got=1
      else
        echo "  resume refused or failed (server ignores Range); restarting from byte 0"
      fi
    fi
    if [ "$got" != "1" ]; then
      rm -f "$out.part"
      if fetch --output "$out.part" "$url"; then
        got=1
      fi
    fi
    if [ "$got" = "1" ] && python3 -I "$PY" check-file --sources "$SOURCES" --filename "$filename" --file "$out.part"; then
      mv "$out.part" "$out"
      ok=1
      break
    fi
    echo "attempt $try for $filename failed; discarding partial file"
    rm -f "$out.part"
    sleep 10
  done
  if [ "$ok" != "1" ]; then
    echo "FATAL: could not obtain a valid copy of $filename after $MAX_TRIES tries" >&2
    exit 1
  fi
done

count="$(find "$DOWNLOAD_DIR/hpl" -maxdepth 1 -name 'Stare_213_*.hpl' | wc -l)"
if [ "$count" != "$EXPECTED" ]; then
  echo "FATAL: expected $EXPECTED files, found $count" >&2
  exit 1
fi
echo "[$(date -Is)] download done dataset=$DATASET_ID files=$count bytes=$(du -sb "$DOWNLOAD_DIR" | cut -f1)"
