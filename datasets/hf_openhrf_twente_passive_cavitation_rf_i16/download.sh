#!/usr/bin/env bash
# Range-fetch 114 raw_data chunks (6 whole passive receive frames from each of
# the 19 acquisitions) of the Open-H-RF twente-cavitation release (Hugging
# Face dataset nvidia/Open-H-RF, pinned revision). Never a whole file (files
# are 420-840 MB each).
#
#  1. twente-cavitation/README.md and the data/ tree listing at the pinned
#     revision: license, contributors and acquisition context re-checked;
#     exactly the 19 pinned files must be listed with the pinned size and LFS
#     sha256 (files.tsv).
#  2. HDF5 metadata, resolved in rounds of aligned 1 MiB blocks:
#     scripts/twente_plan.py prints the blocks it still needs; curl fetches
#     them; repeat until nothing is missing. In the authoring probe every file
#     needed exactly two blocks (block 0 = superblock, object headers, groups,
#     heaps and the whole raw_data chunk B-tree; and the file's last block).
#     The planner checks the superblock checksum and EOF, sampling 27.78 MHz,
#     probe/receive centre frequencies, raw_data shape (400,1,16384,128,1)
#     int16, chunk (1,1,16384,128,1), blosc cd_values (2,2,2,4194304,7,2,5),
#     filter mask 0, then writes plan.tsv (frames 33,100,166,233,300,366).
#  3. One HTTP range per planned chunk (about 1.0-1.9 MB each), validated as a
#     complete blosc1 frame (version 2, flags 0x94, typesize 2, nbytes
#     4,194,304, blocks tiling the frame exactly).
#
# Hugging Face rate-limits bursts of small range requests (HTTP 429 seen while
# probing), so requests are few and large, run with low parallelism, paced by
# PACE seconds, and retried with growing back-off.
# Network I/O is curl only; Python parses what curl wrote.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in
  /*) DATA_ROOT="$DATA_DIR" ;;
  *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;;
esac
DATASET_ID="hf_openhrf_twente_passive_cavitation_rf_i16"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
FILES_TSV="$RECIPE_DIR/files.tsv"
SCRIPTS="$RECIPE_DIR/scripts"
REV="385b5b783dbbbff87dcc12c7af7a025ae39b5cd1"
BASE="https://huggingface.co/datasets/nvidia/Open-H-RF/resolve/$REV/twente-cavitation"
TREE_URL="https://huggingface.co/api/datasets/nvidia/Open-H-RF/tree/$REV/twente-cavitation/data"
JOBS="${JOBS:-2}"
PACE="${PACE:-1}"
MAX_ROUNDS=20
ATTEMPTS="${ATTEMPTS:-6}"

for tool in curl python3 zstd; do
  command -v "$tool" >/dev/null || { echo "FATAL: $tool not found" >&2; exit 1; }
done
mkdir -p "$DOWNLOAD_DIR/meta" "$DOWNLOAD_DIR/chunks" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID revision=$REV jobs=$JOBS pace=${PACE}s"

if [ "${FORCE_DOWNLOAD:-0}" = "1" ]; then
  rm -rf "$DOWNLOAD_DIR/meta" "$DOWNLOAD_DIR/chunks" "$DOWNLOAD_DIR/plan.tsv" "$DOWNLOAD_DIR/files.json"
  mkdir -p "$DOWNLOAD_DIR/meta" "$DOWNLOAD_DIR/chunks"
fi

small_get() {  # url out max_bytes
  rm -f "$2.part"
  curl --fail --silent --show-error --location --retry 8 --retry-delay 15 --retry-all-errors \
    --connect-timeout 30 --max-time 300 --max-filesize "$3" --output "$2.part" "$1"
  mv "$2.part" "$2"
}

# ------------------------------------------------------------ 1. card + listing
small_get "$BASE/README.md" "$DOWNLOAD_DIR/twente-cavitation_README.md" 1000000
python3 -I -B "$SCRIPTS/check_download.py" readme "$DOWNLOAD_DIR/twente-cavitation_README.md"
small_get "$TREE_URL" "$DOWNLOAD_DIR/tree.json" 1000000
python3 -I -B "$SCRIPTS/check_download.py" listing "$FILES_TSV" "$DOWNLOAD_DIR/tree.json"

# ------------------------------------------------------------ 2. metadata rounds
# Each attempt restarts the range cleanly; curl's own --retry honours 429
# Retry-After, the outer loop backs off 30 s, 60 s, ... on top.
fetch_range() {  # url start end out check_kind check_arg
  local url="$1" start="$2" end="$3" out="$4" kind="$5" arg="$6"
  local attempt
  for attempt in $(seq 1 "$ATTEMPTS"); do
    rm -f "$out.part"
    if curl --fail --silent --show-error --location --retry 8 --retry-delay 15 --retry-all-errors \
         --connect-timeout 30 --speed-limit 1024 --speed-time 120 --max-filesize "$((end - start + 1 + 4096))" \
         --range "$start-$end" --output "$out.part" "$url" \
       && python3 -I -B "$SCRIPTS/check_download.py" "$kind" "$out.part" "$arg"; then
      mv "$out.part" "$out"
      sleep "$PACE"
      return 0
    fi
    echo "range $start-$end of ${url##*/} attempt $attempt failed" >&2
    sleep $((attempt * 30))
  done
  echo "FATAL: range $start-$end of ${url##*/}" >&2
  return 1
}

fetch_block() {  # file block start end
  local file="$1" block="$2" start="$3" end="$4"
  local dir="$DOWNLOAD_DIR/meta/${file%.hdf5}"
  mkdir -p "$dir"
  fetch_range "$BASE/data/$file" "$start" "$end" "$dir/$(printf 'blk_%08d.bin' "$block")" block "$((end - start + 1))"
}
export -f fetch_range fetch_block
export DOWNLOAD_DIR BASE SCRIPTS PACE ATTEMPTS

round=0
while :; do
  round=$((round + 1))
  python3 -I -B "$SCRIPTS/twente_plan.py" missing "$FILES_TSV" "$DOWNLOAD_DIR/meta" > "$DOWNLOAD_DIR/missing.tsv"
  n_missing="$(wc -l < "$DOWNLOAD_DIR/missing.tsv" | tr -d ' ')"
  echo "metadata round $round: $n_missing blocks to fetch"
  [ "$n_missing" = 0 ] && break
  [ "$round" -le "$MAX_ROUNDS" ] || { echo "FATAL: metadata did not resolve in $MAX_ROUNDS rounds" >&2; exit 1; }
  tr '\t' ' ' < "$DOWNLOAD_DIR/missing.tsv" | xargs -P "$JOBS" -n 4 bash -c 'fetch_block "$@"' _
done
rm -f "$DOWNLOAD_DIR/missing.tsv"
python3 -I -B "$SCRIPTS/twente_plan.py" plan "$FILES_TSV" "$DOWNLOAD_DIR/meta" "$DOWNLOAD_DIR/plan.tsv" "$DOWNLOAD_DIR/files.json"
echo "metadata bytes: $(du -sb "$DOWNLOAD_DIR/meta" | cut -f1)"

# ------------------------------------------------------------ 3. chunks
fetch_chunk() {  # file frame addr size
  local file="$1" frame="$2" addr="$3" size="$4"
  local out; out="$DOWNLOAD_DIR/chunks/$(printf '%s_f%03d.blosc' "${file%.hdf5}" "$frame")"
  if [ -s "$out" ] && python3 -I -B "$SCRIPTS/check_download.py" chunk "$out" "$size" 2>/dev/null; then
    echo "cache_hit $(basename "$out")"
    return 0
  fi
  rm -f "$out"
  fetch_range "$BASE/data/$file" "$addr" "$((addr + size - 1))" "$out" chunk "$size"
  echo "fetched $(basename "$out") bytes=$size"
}
export -f fetch_chunk

grep -v '^#' "$DOWNLOAD_DIR/plan.tsv" | tr '\t' ' ' | xargs -P "$JOBS" -n 4 bash -c 'fetch_chunk "$@"' _

# ------------------------------------------------------------ realized checksums
n_plan="$(grep -vc '^#' "$DOWNLOAD_DIR/plan.tsv")"
(
  cd "$DOWNLOAD_DIR/chunks"
  printf '# chunk\tbytes\tsha256\n'
  for f in *.blosc; do
    printf '%s\t%s\t%s\n' "$f" "$(wc -c < "$f" | tr -d ' ')" "$(sha256sum "$f" | cut -d' ' -f1)"
  done
) > "$DOWNLOAD_DIR/chunk_sha256.tsv"
n_chunks="$(grep -vc '^#' "$DOWNLOAD_DIR/chunk_sha256.tsv")"
chunk_bytes="$(awk -F'\t' '!/^#/ {s += $2} END {print s}' "$DOWNLOAD_DIR/chunk_sha256.tsv")"
echo "chunks=$n_chunks planned=$n_plan chunk_bytes=$chunk_bytes"
[ "$n_chunks" = "$n_plan" ] || { echo "FATAL: $n_chunks chunk files for $n_plan planned chunks" >&2; exit 1; }
echo "[$(date -Is)] download done dataset=$DATASET_ID"
