#!/usr/bin/env bash
# Download the 3,904 pinned raw Vaisala FD12P present-weather-sensor daily
# files PWyymmdd.DAT (ACTRIS Cloudnet, Lindenberg/DWD, instrument
# fcb1c89a-b443-4692-a1c9-7e17c168629d) listed in sources.tsv (see
# discover.sh), about 470 MB.
#
# 1. Fetch the raw-files listing GET /api/raw-files?instrument=fd12 (~4 MB
#    JSON) and require every pinned record (uuid, filename, date, size, md5,
#    instrument uuid/pid, site, downloadUrl) to be present and unchanged.
#    This is also the liveness check: the download endpoint ignores HTTP
#    Range (a one-byte range GET returns the whole file with HTTP 200), so
#    there are no range probes and no curl -C - (resuming would append a full
#    body to a partial file).  Files are small (median ~119 KB) and are
#    fetched whole into a fresh .part file; a re-run skips files that already
#    match size + md5, which makes the whole download resumable per file.
# 2. Each file must match its pinned size and md5, else it is discarded and
#    re-fetched (up to MAX_TRIES times).
# 3. Finally every file is decoded (scripts/fd12.py check-all): each must
#    hold FD12P '<dd.mm.yyyy> <time> FD ...' lines.
# Anonymous HTTPS only.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in
  /*) DATA_ROOT="$DATA_DIR" ;;
  *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;;
esac
DATASET_ID="cloudnet_lindenberg_fd12p_visibility_mor_u16"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
API="https://cloudnet.fmi.fi/api"
SOURCES="$RECIPE_DIR/sources.tsv"
PY="$RECIPE_DIR/scripts/fd12.py"
EXPECTED=3904
MAX_TRIES=4
UA="openzl-public-datasets-cloudnet/1.0"

mkdir -p "$DOWNLOAD_DIR/dat" "$LOG_DIR"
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

# 1. Listing (re-fetched every run) and pin check.
listing="$DOWNLOAD_DIR/raw_files_fd12.json"
curl --fail --silent --show-error --location \
  --retry 5 --retry-delay 10 --retry-all-errors \
  --connect-timeout 30 --speed-limit 1024 --speed-time 120 \
  --user-agent "$UA" --output "$listing.part" "$API/raw-files?instrument=fd12"
mv "$listing.part" "$listing"
python3 -I "$PY" check-listing --sources "$SOURCES" --listing "$listing"

# 2. Whole-file fetches with size + md5 validation.
n=0; fetched=0
while IFS=$'\t' read -r day uuid filename size md5; do
  n=$((n + 1))
  out="$DOWNLOAD_DIR/dat/$filename"
  if [ -f "$out" ]; then
    if [ "$(stat -c %s "$out")" = "$size" ] && [ "$(md5sum "$out" | cut -d' ' -f1)" = "$md5" ]; then
      continue
    fi
    echo "discarding invalid local copy of $filename"
    rm -f "$out"
  fi
  ok=0
  for try in $(seq 1 "$MAX_TRIES"); do
    rm -f "$out.part"
    if curl --fail --silent --show-error --location \
        --retry 3 --retry-delay 10 --retry-all-errors \
        --connect-timeout 30 --speed-limit 1024 --speed-time 120 \
        --user-agent "$UA" --output "$out.part" \
        "$API/download/raw/$uuid/$filename"; then
      if [ "$(stat -c %s "$out.part")" = "$size" ] && [ "$(md5sum "$out.part" | cut -d' ' -f1)" = "$md5" ]; then
        mv "$out.part" "$out"
        ok=1
        break
      fi
      echo "size/md5 mismatch for $filename ($day) try=$try"
    fi
    echo "attempt $try for $filename failed; retrying"
    sleep 10
  done
  rm -f "$out.part"
  if [ "$ok" != "1" ]; then
    echo "FATAL: could not obtain a valid copy of $filename after $MAX_TRIES tries" >&2
    exit 1
  fi
  fetched=$((fetched + 1))
  if [ $((fetched % 200)) = 0 ]; then
    echo "[$(date -Is)] fetched $fetched new files (at row $n/$EXPECTED, $filename)"
  fi
done < <(tail -n +2 "$SOURCES")

count="$(find "$DOWNLOAD_DIR/dat" -maxdepth 1 -name 'PW*.DAT' | wc -l)"
if [ "$count" != "$EXPECTED" ]; then
  echo "FATAL: expected $EXPECTED files, found $count" >&2
  exit 1
fi

# 3. Semantic check of every file.
python3 -I "$PY" check-all --sources "$SOURCES" --downloads "$DOWNLOAD_DIR"
echo "[$(date -Is)] download done dataset=$DATASET_ID files=$count new=$fetched bytes=$(du -sb "$DOWNLOAD_DIR" | cut -f1)"
