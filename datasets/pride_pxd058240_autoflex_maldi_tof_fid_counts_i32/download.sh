#!/usr/bin/env bash
# Download the six pinned PRIDE PXD058240 Bruker autoflex flex-data zips.
# Plain http is used on ftp.pride.ebi.ac.uk (https does not connect through
# the proxy here). PRIDE publishes no checksums, so every zip is checked
# against its pinned size, pinned central-directory SHA-256 and fid count, and
# every member's CRC-32 is verified by inflating it.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="pride_pxd058240_autoflex_maldi_tof_fid_counts_i32"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
PINS="$RECIPE_DIR/scripts/zips.tsv"
CHECK="$RECIPE_DIR/scripts/check_download.py"
PROJECT_URL="https://www.ebi.ac.uk/pride/ws/archive/v3/projects/PXD058240"
FILES_URL="https://www.ebi.ac.uk/pride/ws/archive/v3/projects/PXD058240/files?pageSize=50&page=0"
BASE_URL="http://ftp.pride.ebi.ac.uk/pride/data/archive/2025/03/PXD058240"
UA="openzl-public-datasets-pride-maldi-fid/1.0"
MAX_ATTEMPTS=6

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

fetch_small() {
  local url="$1" out="$2"
  rm -f "$out.part"
  curl --fail --silent --show-error --location --retry 8 --retry-delay 5 --retry-all-errors \
    --max-time 300 --max-filesize 5000000 --user-agent "$UA" \
    --header "Accept: application/json" --output "$out.part" "$url"
  mv "$out.part" "$out"
}

fetch_small "$PROJECT_URL" "$DOWNLOAD_DIR/project.json"
fetch_small "$FILES_URL" "$DOWNLOAD_DIR/files.json"
python3 -I "$CHECK" metadata "$DOWNLOAD_DIR/project.json" "$DOWNLOAD_DIR/files.json" "$PINS"

while IFS=$'\t' read -r -u 3 name size _rest; do
  case "$name" in ''|'#'*) continue ;; esac
  final="$DOWNLOAD_DIR/$name"
  part="$final.part"
  if [ -f "$final" ] && [ "${FORCE_DOWNLOAD:-0}" != "1" ]; then
    if python3 -I "$CHECK" zip "$final" "$name" "$PINS"; then
      echo "cache_hit $name"
      continue
    fi
    echo "cached $name failed validation; refetching"
    rm -f "$final"
  fi
  [ "${FORCE_DOWNLOAD:-0}" = "1" ] && rm -f "$final" "$part"
  ok=0
  for attempt in $(seq 1 "$MAX_ATTEMPTS"); do
    have=0
    [ -f "$part" ] && have="$(stat -c %s "$part")"
    if [ "$have" -gt "$size" ]; then
      echo "$name: partial file larger than pinned size ($have > $size); restarting"
      rm -f "$part"; have=0
    fi
    if [ "$have" -lt "$size" ]; then
      echo "[$(date -Is)] $name attempt=$attempt resume_from=$have of $size"
      curl --fail --location --silent --show-error -C - \
        --retry 10 --retry-delay 5 --retry-all-errors \
        --speed-limit 1024 --speed-time 120 \
        --user-agent "$UA" --output "$part" "$BASE_URL/$name" || {
          rc=$?
          echo "$name: curl exited $rc on attempt $attempt"
          # 33 = server refused the resume range; start this zip from scratch.
          [ "$rc" = 33 ] && rm -f "$part"
          sleep 10; continue; }
    fi
    have="$(stat -c %s "$part" 2>/dev/null || echo 0)"
    if [ "$have" != "$size" ]; then
      echo "$name: got $have bytes, expected $size"
      # A short HTML error body such as '<html><body>kErrorRead</body></html>'
      # can land in place of a resumed range; drop any non-zip prefix.
      if [ "$have" -lt 4096 ] || ! head -c 4 "$part" | grep -q "PK"; then rm -f "$part"; fi
      sleep 10
      continue
    fi
    if python3 -I "$CHECK" zip "$part" "$name" "$PINS"; then
      mv "$part" "$final"
      ok=1
      break
    fi
    echo "$name: full-size payload failed zip/CRC validation; discarding and refetching"
    rm -f "$part"
    sleep 10
  done
  if [ "$ok" != 1 ]; then
    echo "FATAL: $name could not be fetched and validated after $MAX_ATTEMPTS attempts" >&2
    exit 1
  fi
done 3< "$PINS"

echo "[$(date -Is)] download done dataset=$DATASET_ID"
du -sb "$DOWNLOAD_DIR"
