#!/usr/bin/env bash
# Download the pinned FCC MBA raw January 2023 archive plus the data dictionary,
# then stream-validate the archive (gzip integrity, member list, curr_webget.csv
# header and integer bytes_sec). Nothing is extracted to disk.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="fcc_mba_samknows_webget_throughput_u32"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"

BASE_URL="https://data.fcc.gov/download/measuring-broadband-america/2023"
ARCHIVE_NAME="data-raw-2023-jan.tar.gz"
ARCHIVE_BYTES=2106228474
ARCHIVE_LAST_MODIFIED="Wed, 10 May 2023 12:54:02 GMT"
MEMBER_NAME="202301/curr_webget.csv"
DICT_NAME="data-dictionary-sept2022.xlsx"
DICT_BYTES=14731
# Recorded from the first validated fetch (2026-11-30); FCC publishes no checksum.
ARCHIVE_SHA256="ead5eac83acfac92cd190cc02a3914a65d31c8d72cbb85674aec91455350cafd"
DICT_SHA256="6ae96aae021fa74e36f7de6d6a3b63d83102234838882e3bc00536f6a406ec98"
UA="Mozilla/5.0 (openzl-public-datasets fcc-mba-webget/1.0)"

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

# --- data dictionary (small, pinned by sha256) -------------------------------
dict_path="$DOWNLOAD_DIR/$DICT_NAME"
if [ ! -s "$dict_path" ] || ! printf '%s  %s\n' "$DICT_SHA256" "$dict_path" | sha256sum --check --status; then
  rm -f "$dict_path" "$dict_path.part"
  curl --fail --silent --show-error --location --retry 5 --retry-delay 3 \
    --max-time 120 --max-filesize 1000000 --user-agent "$UA" \
    --output "$dict_path.part" "$BASE_URL/$DICT_NAME"
  mv "$dict_path.part" "$dict_path"
fi
printf '%s  %s\n' "$DICT_SHA256" "$dict_path" | sha256sum --check --status || {
  echo "FATAL: data dictionary sha256 mismatch" >&2; exit 1; }
[ "$(wc -c < "$dict_path" | tr -d ' ')" = "$DICT_BYTES" ] || { echo "FATAL: dictionary size changed" >&2; exit 1; }
echo "dictionary_ok bytes=$DICT_BYTES sha256=$DICT_SHA256"

# --- remote identity check (HEAD) --------------------------------------------
archive_url="$BASE_URL/$ARCHIVE_NAME"
archive_path="$DOWNLOAD_DIR/$ARCHIVE_NAME"
head_file="$DOWNLOAD_DIR/$ARCHIVE_NAME.head"
curl --fail --silent --show-error --location --head --retry 5 --retry-delay 3 \
  --max-time 120 --user-agent "$UA" --output "$head_file" "$archive_url"
remote_len="$(grep -i '^content-length:' "$head_file" | tail -1 | tr -d '\r' | awk '{print $2}')"
remote_lm="$(grep -i '^last-modified:' "$head_file" | tail -1 | tr -d '\r' | cut -d' ' -f2-)"
echo "remote content-length=$remote_len last-modified=$remote_lm"
if [ "$remote_len" != "$ARCHIVE_BYTES" ]; then
  echo "FATAL: remote archive size changed (expected $ARCHIVE_BYTES, got $remote_len)" >&2; exit 1
fi
if [ "$remote_lm" != "$ARCHIVE_LAST_MODIFIED" ]; then
  echo "FATAL: remote archive Last-Modified changed (expected '$ARCHIVE_LAST_MODIFIED', got '$remote_lm')" >&2; exit 1
fi

# --- archive (resumable, stall-bounded, no hard max-time) --------------------
if [ -f "$archive_path" ] && [ "$(wc -c < "$archive_path" | tr -d ' ')" = "$ARCHIVE_BYTES" ]; then
  echo "cache_hit archive=$archive_path"
else
  rm -f "$archive_path"
  if [ -f "$archive_path.part" ]; then
    part_len="$(wc -c < "$archive_path.part" | tr -d ' ')"
    if [ "$part_len" -gt "$ARCHIVE_BYTES" ]; then rm -f "$archive_path.part"; fi
  fi
  attempt=0
  until [ -f "$archive_path.part" ] && [ "$(wc -c < "$archive_path.part" | tr -d ' ')" = "$ARCHIVE_BYTES" ]; do
    attempt=$((attempt + 1))
    if [ "$attempt" -gt 8 ]; then echo "FATAL: archive download did not complete" >&2; exit 1; fi
    echo "[$(date -Is)] curl attempt=$attempt resume_from=$( [ -f "$archive_path.part" ] && wc -c < "$archive_path.part" || echo 0)"
    curl --fail --location --silent --show-error -C - \
      --retry 10 --retry-delay 5 --retry-all-errors \
      --speed-limit 1024 --speed-time 120 \
      --max-filesize "$((ARCHIVE_BYTES + 1))" --user-agent "$UA" \
      --output "$archive_path.part" "$archive_url" || echo "curl exited $? (will resume)"
  done
  mv "$archive_path.part" "$archive_path"
fi
echo "archive_bytes_ok bytes=$ARCHIVE_BYTES"

# --- semantic validation: stream the whole archive once ------------------------
marker="$DOWNLOAD_DIR/archive_validation.json"
if [ -s "$marker" ] && [ "${FORCE_VALIDATE:-0}" != "1" ] \
   && python3 -I -c 'import json,sys; d=json.load(open(sys.argv[1])); sys.exit(0 if d.get("ok") and d.get("archive_bytes")==int(sys.argv[2]) and d.get("archive_sha256")==sys.argv[3] else 1)' "$marker" "$ARCHIVE_BYTES" "$ARCHIVE_SHA256"; then
  echo "validation_cache_hit marker=$marker"
else
  rm -f "$marker"
  sha="$(sha256sum "$archive_path" | awk '{print $1}')"
  echo "archive_sha256=$sha"
  [ "$sha" = "$ARCHIVE_SHA256" ] || { echo "FATAL: archive sha256 $sha != pinned $ARCHIVE_SHA256 (upstream changed?)" >&2; exit 1; }
  python3 -I "$RECIPE_DIR/scripts/validate_archive.py" \
    --archive "$archive_path" --member "$MEMBER_NAME" \
    --members-out "$DOWNLOAD_DIR/archive_members.tsv" \
    --marker "$marker" --archive-bytes "$ARCHIVE_BYTES" --archive-sha256 "$sha"
fi

echo "[$(date -Is)] download done dataset=$DATASET_ID"
