#!/usr/bin/env bash
# Range-fetch 48 raw_data chunks (3 per file, 17 whole transmit events each)
# from the 16 in-vivo forearm files of the Open-H-RF us4us ring-array USCT
# release (Hugging Face dataset nvidia/Open-H-RF, pinned revision). Never a
# whole file (files are 1.89-1.93 GB each).
#
#  1. us4us/README.md and the data/ tree listing at the pinned revision:
#     license and acquisition context re-checked; every pinned file's size and
#     LFS sha256 must match files.tsv.
#  2. HDF5 metadata, resolved in rounds: scripts/us4us_plan.py prints the
#     16 KiB blocks it still needs (superblock, object headers, group B-trees,
#     heaps, raw_data chunk B-tree nodes on the path to each planned chunk);
#     curl fetches them; repeat until nothing is missing (about 9 rounds,
#     about 8 blocks per file). The planner checks the superblock checksum and
#     EOF, probe/name == usct, subject type human, sampling 8.125 MHz, centre
#     2 MHz, raw_data shape (10,1024,470,512,1) int16, chunk (1,17,470,512,1),
#     blosc cd_values (2,2,2,8181760,7,2,5), then writes plan.tsv.
#  3. One HTTP range per planned chunk (about 3.0-3.2 MB each), validated as a
#     complete blosc1 frame (version 2, flags 0x94, typesize 2, nbytes
#     8,181,760, blocks tiling the frame exactly).
#
# Network I/O is curl only; Python parses what curl wrote.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in
  /*) DATA_ROOT="$DATA_DIR" ;;
  *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;;
esac
DATASET_ID="hf_openhrf_us4us_ring_usct_forearm_rf_i16"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
FILES_TSV="$RECIPE_DIR/files.tsv"
SCRIPTS="$RECIPE_DIR/scripts"
REV="385b5b783dbbbff87dcc12c7af7a025ae39b5cd1"
BASE="https://huggingface.co/datasets/nvidia/Open-H-RF/resolve/$REV/us4us"
TREE_URL="https://huggingface.co/api/datasets/nvidia/Open-H-RF/tree/$REV/us4us/data"
JOBS="${JOBS:-6}"
MAX_ROUNDS=40
CHUNK_ATTEMPTS="${CHUNK_ATTEMPTS:-5}"

for tool in curl python3 zstd; do
  command -v "$tool" >/dev/null || { echo "FATAL: $tool not found" >&2; exit 1; }
done
mkdir -p "$DOWNLOAD_DIR/meta" "$DOWNLOAD_DIR/chunks" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID revision=$REV"

if [ "${FORCE_DOWNLOAD:-0}" = "1" ]; then
  rm -rf "$DOWNLOAD_DIR/meta" "$DOWNLOAD_DIR/chunks" "$DOWNLOAD_DIR/plan.tsv" "$DOWNLOAD_DIR/files.json"
  mkdir -p "$DOWNLOAD_DIR/meta" "$DOWNLOAD_DIR/chunks"
fi

small_get() {  # url out max_bytes
  rm -f "$2.part"
  curl --fail --silent --show-error --location --retry 5 --retry-delay 5 --retry-all-errors \
    --connect-timeout 30 --max-time 300 --max-filesize "$3" --output "$2.part" "$1"
  mv "$2.part" "$2"
}

# ------------------------------------------------------------ 1. card + listing
small_get "$BASE/README.md" "$DOWNLOAD_DIR/us4us_README.md" 1000000
python3 -I -B "$SCRIPTS/check_download.py" readme "$DOWNLOAD_DIR/us4us_README.md"
small_get "$TREE_URL" "$DOWNLOAD_DIR/tree.json" 1000000
python3 -I -B "$SCRIPTS/check_download.py" listing "$FILES_TSV" "$DOWNLOAD_DIR/tree.json"

# ------------------------------------------------------------ 2. metadata rounds
fetch_block() {  # file block start end
  local file="$1" block="$2" start="$3" end="$4"
  local dir="$DOWNLOAD_DIR/meta/${file%.hdf5}"
  local out; out="$dir/$(printf 'blk_%08d.bin' "$block")"
  local attempt
  mkdir -p "$dir"
  for attempt in 1 2 3 4 5; do
    rm -f "$out.part"
    if curl --fail --silent --show-error --location --retry 5 --retry-delay 5 --retry-all-errors \
         --connect-timeout 30 --max-time 300 --range "$start-$end" \
         --output "$out.part" "$BASE/data/$file" \
       && python3 -I -B "$SCRIPTS/check_download.py" block "$out.part" "$((end - start + 1))"; then
      mv "$out.part" "$out"
      return 0
    fi
    sleep $((attempt * 10))
  done
  echo "FATAL: block $block of $file" >&2
  return 1
}
export -f fetch_block
export DOWNLOAD_DIR BASE SCRIPTS

round=0
while :; do
  round=$((round + 1))
  python3 -I -B "$SCRIPTS/us4us_plan.py" missing "$FILES_TSV" "$DOWNLOAD_DIR/meta" > "$DOWNLOAD_DIR/missing.tsv"
  n_missing="$(wc -l < "$DOWNLOAD_DIR/missing.tsv" | tr -d ' ')"
  echo "metadata round $round: $n_missing blocks to fetch"
  [ "$n_missing" = 0 ] && break
  [ "$round" -le "$MAX_ROUNDS" ] || { echo "FATAL: metadata did not resolve in $MAX_ROUNDS rounds" >&2; exit 1; }
  tr '\t' ' ' < "$DOWNLOAD_DIR/missing.tsv" | xargs -P "$JOBS" -n 4 bash -c 'fetch_block "$@"' _
done
rm -f "$DOWNLOAD_DIR/missing.tsv"
python3 -I -B "$SCRIPTS/us4us_plan.py" plan "$FILES_TSV" "$DOWNLOAD_DIR/meta" "$DOWNLOAD_DIR/plan.tsv" "$DOWNLOAD_DIR/files.json"
echo "metadata bytes: $(du -sb "$DOWNLOAD_DIR/meta" | cut -f1)"

# ------------------------------------------------------------ 3. chunks
fetch_chunk() {  # file slice chunk_index addr size
  local file="$1" slice="$2" chunk="$3" addr="$4" size="$5"
  local stem="${file%.hdf5}"
  local out; out="$DOWNLOAD_DIR/chunks/$(printf '%s_sl%d_c%02d.blosc' "$stem" "$slice" "$chunk")"
  if [ -s "$out" ] && python3 -I -B "$SCRIPTS/check_download.py" chunk "$out" "$size" 2>/dev/null; then
    echo "cache_hit $(basename "$out")"
    return 0
  fi
  rm -f "$out"
  # Chunks are ~3 MB: each attempt restarts the range cleanly (stall-based
  # abort via --speed-limit/--speed-time, no hard --max-time).
  local attempt
  for attempt in $(seq 1 "$CHUNK_ATTEMPTS"); do
    rm -f "$out.part"
    if curl --fail --silent --show-error --location --retry 10 --retry-delay 5 --retry-all-errors \
         --connect-timeout 30 --speed-limit 1024 --speed-time 120 --max-filesize "$((size + 4096))" \
         --range "$addr-$((addr + size - 1))" --output "$out.part" "$BASE/data/$file" \
       && python3 -I -B "$SCRIPTS/check_download.py" chunk "$out.part" "$size"; then
      mv "$out.part" "$out"
      echo "fetched $(basename "$out") bytes=$size"
      return 0
    fi
    echo "chunk $(basename "$out") attempt $attempt failed" >&2
    sleep $((attempt * 15))
  done
  echo "FATAL: chunk slice $slice chunk $chunk of $file" >&2
  return 1
}
export -f fetch_chunk
export CHUNK_ATTEMPTS

grep -v '^#' "$DOWNLOAD_DIR/plan.tsv" | cut -f1,2,3,5,6 | tr '\t' ' ' \
  | xargs -P "$JOBS" -n 5 bash -c 'fetch_chunk "$@"' _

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
