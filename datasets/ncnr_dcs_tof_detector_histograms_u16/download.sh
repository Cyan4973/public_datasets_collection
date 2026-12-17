#!/usr/bin/env bash
# Download the pinned DCS run files listed in sources.tsv (691 .dcs.gz
# files, 324922638 bytes; candidate pool of up to 8 per cycle, 89 cycles
# 200512..202610). Files are fetched in batches of 25 URLs per curl process
# with a pause between batches. Every file must match its pinned size and the
# server-listed SHA-256 before it is renamed into place, so the run is
# resumable: verified files are skipped on re-run. A final audit re-hashes
# everything and checks the payloads are gzip'd Octave-1-L DCS run files.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="ncnr_dcs_tof_detector_histograms_u16"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
RAW_DIR="$DOWNLOAD_DIR/raw"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
SOURCES="$RECIPE_DIR/sources.tsv"
PY="$RECIPE_DIR/scripts/dcs_recipe.py"
UA="openzl-public-datasets-ncnr-dcs-download/1.0"
BASE_URL="https://www.ncnr.nist.gov/pub/ncnrdata/dcs/"
BATCH=25
PAUSE_SECONDS=1
EXPECTED_FILES=691
EXPECTED_BYTES=324922638

mkdir -p "$RAW_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

# Pinned plan sanity.
read -r n_files n_bytes < <(awk -F'\t' 'NR>1 {n++; b+=$2} END {print n, b}' "$SOURCES")
if [ "$n_files" != "$EXPECTED_FILES" ] || [ "$n_bytes" != "$EXPECTED_BYTES" ]; then
  echo "FATAL: sources.tsv changed: files=$n_files bytes=$n_bytes" >&2
  exit 1
fi

# Liveness: one-byte range request on the first pinned file.
first_url="$BASE_URL$(awk -F'\t' 'NR==2 {print $1}' "$SOURCES")"
curl --fail --silent --show-error --location --max-time 60 --range 0-0 \
  --user-agent "$UA" --output /dev/null "$first_url"

TMP_DIR="$(mktemp -d "$DOWNLOAD_DIR/.batch.XXXXXX")"
trap 'rm -rf "$TMP_DIR"' EXIT

for pass in 1 2 3 4 5; do
  # Pending = pinned files not yet present (only verified files are renamed
  # into place, so presence implies a previous successful check).
  awk -F'\t' -v base="$BASE_URL" 'NR>1 {f=$1; gsub("/", "__", f); print f"\t"base $1}' "$SOURCES" | while IFS=$'\t' read -r name url; do
    [ -f "$RAW_DIR/$name" ] || printf '%s\t%s\n' "$name" "$url"
  done > "$TMP_DIR/pending.tsv"
  pending="$(wc -l < "$TMP_DIR/pending.tsv" | tr -d ' ')"
  echo "pass=$pass pending=$pending"
  [ "$pending" = "0" ] && break
  split -l "$BATCH" -d -a 4 "$TMP_DIR/pending.tsv" "$TMP_DIR/chunk."
  done_count=0
  for chunk in "$TMP_DIR"/chunk.*; do
    : > "$TMP_DIR/curl.cfg"
    : > "$TMP_DIR/names.txt"
    while IFS=$'\t' read -r name url; do
      rm -f "$RAW_DIR/$name.part"
      printf 'url = "%s"\noutput = "%s"\n' "$url" "$RAW_DIR/$name.part" >> "$TMP_DIR/curl.cfg"
      printf '%s\n' "$name" >> "$TMP_DIR/names.txt"
    done < "$chunk"
    rc=0
    curl --fail --silent --show-error --location --globoff \
      --retry 5 --retry-delay 5 --connect-timeout 30 \
      --speed-limit 1024 --speed-time 120 --max-filesize 2100000 \
      --user-agent "$UA" --config "$TMP_DIR/curl.cfg" || rc=$?
    [ "$rc" = "0" ] || echo "warn: curl exit=$rc for $(basename "$chunk") (failed files retried next pass)"
    python3 -I "$PY" check --sources "$SOURCES" --raw-dir "$RAW_DIR" --names "$TMP_DIR/names.txt" \
      | grep -v "^batch_check ok=$BATCH missing_or_bad=0\$" || true
    rm -f "$chunk"
    done_count=$((done_count + $(wc -l < "$TMP_DIR/names.txt")))
    if [ $((done_count % 100)) -lt "$BATCH" ]; then
      echo "[$(date -Is)] pass=$pass progress=$done_count/$pending"
    fi
    sleep "$PAUSE_SECONDS"
  done
  [ "$pass" = "5" ] || sleep 15
done
find "$RAW_DIR" -name '*.part' -delete

# Full audit: every pinned file present with exact size/SHA-256, and the
# payloads gunzip to Octave-1-L ('Octave-1-L' magic, IEEE-LE byte, first
# variable 'command') on >= 98% of files, else they are not DCS run files.
python3 -I "$PY" audit --sources "$SOURCES" --raw-dir "$RAW_DIR" \
  --report "$DOWNLOAD_DIR/download_audit.json"

echo "[$(date -Is)] download done dataset=$DATASET_ID files=$EXPECTED_FILES bytes=$EXPECTED_BYTES"
