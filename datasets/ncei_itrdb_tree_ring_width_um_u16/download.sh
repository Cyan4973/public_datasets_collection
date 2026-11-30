#!/usr/bin/env bash
# Fetch the 6,635 pinned ITRDB total-ring-width Tucson files (sources.tsv,
# 404,169,894 bytes) from NOAA NCEI into $DATA_DIR/downloads/<id>/rwl/.
# Batched curl (connection reuse), throttled between batches, resumable at
# file granularity: files already present at their pinned size are skipped.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="ncei_itrdb_tree_ring_width_um_u16"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
RWL_DIR="$DOWNLOAD_DIR/rwl"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
SOURCES="$RECIPE_DIR/sources.tsv"
HELPER="$RECIPE_DIR/scripts/dl_helper.py"
BATCH_SIZE="${BATCH_SIZE:-100}"
BATCH_PAUSE="${BATCH_PAUSE:-2}"
MAX_PASSES="${MAX_PASSES:-5}"
MAX_DRIFT="${MAX_DRIFT:-25}"
EXPECTED_FILES=6635
EXPECTED_BYTES=404169894
UA="openzl-public-datasets-itrdb-download/1.0"

mkdir -p "$RWL_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

# Pin sanity: the file list itself must be the reviewed one.
n_files=$(($(wc -l < "$SOURCES") - 1))
n_bytes=$(awk -F'\t' 'NR>1{s+=$3}END{printf "%d", s}' "$SOURCES")
[[ "$n_files" == "$EXPECTED_FILES" && "$n_bytes" == "$EXPECTED_BYTES" ]] || {
  echo "sources.tsv changed: files=$n_files bytes=$n_bytes" >&2; exit 1; }

# Liveness: one-byte range GET on the first pinned file.
first_url=$(awk -F'\t' 'NR==2{print $5}' "$SOURCES")
curl --fail --silent --show-error --location --range 0-0 --max-time 60 \
  --user-agent "$UA" --output /dev/null "$first_url"
echo "liveness ok url=$first_url"

WORK="$DOWNLOAD_DIR/.work"
mkdir -p "$WORK"
for pass in $(seq 1 "$MAX_PASSES"); do
  pending=$(python3 -I "$HELPER" plan "$SOURCES" "$RWL_DIR" "$WORK/all.cfg")
  echo "[$(date -Is)] pass=$pass pending=$pending"
  [[ "$pending" -gt 0 ]] || break
  rm -f "$WORK"/batch_*
  split -l $((BATCH_SIZE * 2)) -d -a 4 "$WORK/all.cfg" "$WORK/batch_"
  nb=0
  for cfg in "$WORK"/batch_*; do
    : > "$WORK/writeout.tsv"
    curl --config "$cfg" --fail --silent --show-error --location \
      --retry 5 --retry-delay 5 --retry-all-errors --connect-timeout 30 \
      --speed-limit 1024 --speed-time 120 --max-filesize 20000000 \
      --user-agent "$UA" \
      --write-out '%{exitcode}\t%{http_code}\t%{size_download}\t%{filename_effective}\n' \
      >> "$WORK/writeout.tsv" || true
    python3 -I "$HELPER" settle "$SOURCES" "$RWL_DIR" "$WORK/writeout.tsv" \
      | grep -v '^settle promoted=[0-9]* failed=0 drifted=0$' || true
    nb=$((nb + 1))
    if (( nb % 10 == 0 )); then
      echo "[$(date -Is)] pass=$pass batches_done=$nb"
    fi
    sleep "$BATCH_PAUSE"
  done
  if [[ "$pass" -lt "$MAX_PASSES" ]]; then sleep $((pass * 10)); fi
done

python3 -I "$HELPER" final "$SOURCES" "$RWL_DIR" "$DOWNLOAD_DIR/download_manifest.tsv" "$MAX_DRIFT"
rm -rf "$WORK"
echo "[$(date -Is)] download done dataset=$DATASET_ID"
