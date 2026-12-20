#!/usr/bin/env bash
# Range-fetch the processed_log/CAN/raw_can/{src,data,t,address} members of
# every Toyota RAV4 segment (chunks 1-2) of comma2k19 from the pinned ZIP64
# chunk archives on Hugging Face, without downloading the ~17.8 GB archives.
#
# 1. Small evidence files (HF card, comma2k19 GitHub LICENSE/README, openpilot
#    v0.5.13 LICENSE, RAV4 DBC, toyotacan.py and carstate.py at the pinned
#    v0.5.13 commit), SHA-256 pinned.
# 2. Per chunk: archive identity (resolve HEAD), 4 KiB ZIP64 tail, central
#    directory (SHA-256 pinned), plan of one contiguous byte range per segment
#    covering its four raw_can members (plan SHA-256 pinned; every segment
#    directory must belong to RAV4 dongle b0c9d2329ad1606b).
# 3. Fetch the 382 ranges (~419 MB) with curl (parallel; existing exact-length
#    files are kept, so re-runs resume), then validate: local headers vs
#    central directory, inflate, CRC32, NPY dtype/shape (<i8 address/src,
#    |S8 data, <f8 t, equal lengths). Corrupt ranges are refetched.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ABS="$DATA_DIR" ;; *) DATA_ABS="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="comma2k19_rav4_can_gas_pedal_u8"
REVISION="4bff77c7254c654c28d4c2726186b4e825adccee"
RAW_BASE="https://huggingface.co/datasets/commaai/comma2k19/resolve/$REVISION/raw_data"
DOWNLOAD_DIR="$DATA_ABS/downloads/$DATASET_ID"
SMALL_DIR="$DOWNLOAD_DIR/small"
CHUNK_DIR="$DOWNLOAD_DIR/chunks"
PLAN_DIR="$DOWNLOAD_DIR/plan"
MEMBERS_DIR="$DOWNLOAD_DIR/members"
LOG_DIR="$DATA_ABS/logs/$DATASET_ID"
PY="$RECIPE_DIR/scripts/rav4_gas_pedal.py"
CHUNKS_TSV="$RECIPE_DIR/chunks.tsv"
SMALL_TSV="$RECIPE_DIR/small_files.tsv"
TAIL_BYTES=4096
PARALLEL="${COMMA2K19_PARALLEL:-6}"
MAX_ROUNDS=6
UA="openzl-public-datasets-comma2k19-rav4-can/1.0"

mkdir -p "$SMALL_DIR" "$CHUNK_DIR" "$PLAN_DIR" "$MEMBERS_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID revision=$REVISION parallel=$PARALLEL"

if [ "${FORCE_DOWNLOAD:-0}" = "1" ]; then
  rm -rf "$SMALL_DIR" "$CHUNK_DIR" "$PLAN_DIR" "$MEMBERS_DIR"
  mkdir -p "$SMALL_DIR" "$CHUNK_DIR" "$PLAN_DIR" "$MEMBERS_DIR"
fi

python3 -I "$PY" selftest

# Fetch an exact byte range; reuse an existing file of the exact length.
fetch_range() {
  local url="$1" start="$2" end="$3" output="$4"
  local length=$((end - start + 1))
  if [ -f "$output" ] && [ "$(stat -c %s "$output")" = "$length" ]; then
    echo "cache_hit bytes=$length file=${output#"$DATA_ABS/"}"
    return 0
  fi
  rm -f "$output" "$output.part"
  curl --globoff --fail --silent --show-error --location \
    --retry 5 --retry-delay 3 --retry-all-errors --max-time 900 \
    --speed-limit 1024 --speed-time 120 \
    --max-filesize "$((length + 4096))" --range "$start-$end" \
    --user-agent "$UA" --output "$output.part" "$url"
  local got
  got="$(stat -c %s "$output.part")"
  if [ "$got" != "$length" ]; then
    rm -f "$output.part"
    echo "FATAL: range $start-$end of $url returned $got bytes, expected $length" >&2
    return 1
  fi
  mv "$output.part" "$output"
  echo "fetched bytes=$length file=${output#"$DATA_ABS/"}"
}

# 1. Small pinned evidence files.
while IFS=$'\t' read -r -u 3 name size sha url; do
  [ "$name" != "name" ] || continue
  target="$SMALL_DIR/$name"
  if [ -f "$target" ] && [ "$(stat -c %s "$target")" = "$size" ]; then
    continue
  fi
  curl --globoff --fail --silent --show-error --location \
    --retry 5 --retry-delay 3 --retry-all-errors --max-time 120 --max-filesize 1000000 \
    --user-agent "$UA" --output "$target.part" "$url"
  mv "$target.part" "$target"
  echo "fetched small file $name ($size bytes)"
done 3< "$SMALL_TSV"
python3 -I "$PY" check-small --table "$SMALL_TSV" --dir "$SMALL_DIR"

# 2. Per chunk: identity, ZIP64 tail, central directory, segment plan.
chunk_count=0
while IFS=$'\t' read -r -u 3 chunk archive_bytes lfs_sha256 _eocd64 cd_offset cd_bytes _entries cd_sha256 segments range_bytes _npy _plan; do
  [ "$chunk" != "chunk" ] || continue
  kk="$(printf '%02d' "$chunk")"
  url="$RAW_BASE/Chunk_$chunk.zip"
  echo "chunk=$chunk archive_bytes=$archive_bytes segments=$segments range_bytes=$range_bytes"

  head_file="$CHUNK_DIR/Chunk_$kk.head.txt"
  curl --globoff --silent --show-error --head \
    --retry 5 --retry-delay 3 --retry-all-errors --max-time 120 \
    --user-agent "$UA" --output "$head_file.part" "$url"
  mv "$head_file.part" "$head_file"
  python3 -I "$PY" check-head --headers "$head_file" --chunk "$chunk" --size "$archive_bytes" --sha256 "$lfs_sha256"

  tail_file="$CHUNK_DIR/Chunk_$kk.tail.bin"
  fetch_range "$url" "$((archive_bytes - TAIL_BYTES))" "$((archive_bytes - 1))" "$tail_file"
  python3 -I "$PY" check-tail --chunks "$CHUNKS_TSV" --chunk "$chunk" --tail "$tail_file" || { rm -f "$tail_file"; exit 1; }

  cd_file="$CHUNK_DIR/Chunk_$kk.central_directory.bin"
  fetch_range "$url" "$cd_offset" "$((cd_offset + cd_bytes - 1))" "$cd_file"
  printf '%s  %s\n' "$cd_sha256" "$cd_file" | sha256sum --check --status || {
    rm -f "$cd_file"
    echo "FATAL: central directory SHA-256 mismatch for chunk $chunk" >&2
    exit 1
  }
  python3 -I "$PY" plan --chunks "$CHUNKS_TSV" --chunk "$chunk" --cd "$cd_file" --out "$PLAN_DIR/chunk_$kk.plan.tsv"
  chunk_count=$((chunk_count + 1))
done 3< "$CHUNKS_TSV"
[ "$chunk_count" = 2 ] || { echo "FATAL: expected 2 chunks, planned $chunk_count" >&2; exit 1; }

# 3. Segment ranges. Failures are retried in later rounds; validate deletes
#    transport-corrupt ranges so they are refetched.
fetch_segment() {
  local chunk="$1" start="$2" end="$3" rel="$4"
  local length=$((end - start + 1))
  local target="$MEMBERS_DIR/$rel"
  mkdir -p "$(dirname "$target")"
  rm -f "$target.part"
  if curl --globoff --fail --silent --show-error --location \
      --retry 5 --retry-delay 3 --retry-all-errors --max-time 600 \
      --speed-limit 1024 --speed-time 60 \
      --max-filesize "$((length + 4096))" --range "$start-$end" \
      --user-agent "$UA" --output "$target.part" "$RAW_BASE/Chunk_$chunk.zip"; then
    local got
    got="$(stat -c %s "$target.part" 2>/dev/null || echo 0)"
    if [ "$got" = "$length" ]; then
      mv "$target.part" "$target"
      return 0
    fi
    echo "segment_wrong_length rel=$rel got=$got expected=$length"
  else
    echo "segment_fetch_failed rel=$rel"
  fi
  rm -f "$target.part"
  return 0
}
export -f fetch_segment
export MEMBERS_DIR RAW_BASE UA

ok=0
for round in $(seq 1 "$MAX_ROUNDS"); do
  pending="$(python3 -I "$PY" pending --plan-dir "$PLAN_DIR" --members-dir "$MEMBERS_DIR" --count)"
  echo "[$(date -Is)] round=$round pending_segments=$pending"
  if [ "$pending" != "0" ]; then
    for chunk in 1 2; do
      chunk_pending="$(python3 -I "$PY" pending --plan-dir "$PLAN_DIR" --members-dir "$MEMBERS_DIR" --chunk "$chunk" --count)"
      [ "$chunk_pending" != "0" ] || continue
      python3 -I "$PY" pending --plan-dir "$PLAN_DIR" --members-dir "$MEMBERS_DIR" --chunk "$chunk" \
        | xargs -r -P "$PARALLEL" -n 4 bash -c 'fetch_segment "$@"' _
      left="$(python3 -I "$PY" pending --plan-dir "$PLAN_DIR" --members-dir "$MEMBERS_DIR" --chunk "$chunk" --count)"
      echo "[$(date -Is)] round=$round chunk=$chunk requested=$chunk_pending still_missing=$left"
    done
  fi
  set +e
  python3 -I "$PY" validate --plan-dir "$PLAN_DIR" --members-dir "$MEMBERS_DIR" \
    --summary "$DOWNLOAD_DIR/download_summary.json"
  rc=$?
  set -e
  if [ "$rc" = 0 ]; then
    ok=1
    break
  fi
  if [ "$rc" != 3 ]; then
    echo "FATAL: segment validation failed (rc=$rc)" >&2
    exit 1
  fi
  sleep $((round * 15))
done
[ "$ok" = 1 ] || { echo "FATAL: segments still missing or corrupt after $MAX_ROUNDS rounds" >&2; exit 1; }

echo "download_bytes_on_disk=$(du -sb "$DOWNLOAD_DIR" | cut -f1)"
echo "[$(date -Is)] download done dataset=$DATASET_ID"
