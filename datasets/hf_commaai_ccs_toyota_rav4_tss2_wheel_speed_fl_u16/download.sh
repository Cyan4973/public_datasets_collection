#!/usr/bin/env bash
# Fetch the pinned commaCarSegments TOYOTA_RAV4_TSS2 rlogs listed in
# segments.tsv (2,385 one-minute segments, 3,357,763,006 bytes) plus the
# small evidence files in small_files.tsv, from the HF dataset revision
# edb6480d0e0b5775fde7150c01bcdd5b78d0ad32 and pinned GitHub commits.
#
# 1. small files (database.json, HF card, cereal log.capnp, LICENSEs, DBCs)
#    are SHA-256 checked, and the schema/DBC lines the decode relies on are
#    re-checked;
# 2. segments.tsv must equal the selection re-derived from database.json;
# 3. every rlog is fetched resumably (curl -C -, stall-based abort, no
#    --max-time) into a .part file and renamed once its size is exact;
# 4. validation: size and LFS SHA-256 must match segments.tsv, the payload
#    must be a zstd frame that decodes to cereal Events with Event.can lists.
#    Only a SHA-256 mismatch triggers delete-and-refetch; a pinned file that
#    fails to decode is fatal. A pinned file without WHEEL_SPEEDS (0xAA)
#    frames is genuine source content (build drops it); more than 1% such
#    files, or no 0xAA frames at all, is fatal.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ABS="$DATA_DIR" ;; *) DATA_ABS="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="hf_commaai_ccs_toyota_rav4_tss2_wheel_speed_fl_u16"
REVISION="edb6480d0e0b5775fde7150c01bcdd5b78d0ad32"
SEG_BASE="https://huggingface.co/datasets/commaai/commaCarSegments/resolve/$REVISION/segments"
DOWNLOAD_DIR="$DATA_ABS/downloads/$DATASET_ID"
SMALL_DIR="$DOWNLOAD_DIR/small"
RLOG_DIR="$DOWNLOAD_DIR/rlogs"
LOG_DIR="$DATA_ABS/logs/$DATASET_ID"
PY="$RECIPE_DIR/scripts/ccs_wheel.py"
PLAN="$RECIPE_DIR/segments.tsv"
SMALL_TSV="$RECIPE_DIR/small_files.tsv"
PARALLEL="${CCS_PARALLEL:-8}"
MAX_ROUNDS=8
UA="openzl-public-datasets-ccs-rav4/1.0"

mkdir -p "$SMALL_DIR" "$RLOG_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID revision=$REVISION parallel=$PARALLEL"

python3 -I "$PY" selftest

# 1. Small pinned evidence files.
while IFS=$'\t' read -r -u 3 name size sha url; do
  [ "$name" != "name" ] || continue
  target="$SMALL_DIR/$name"
  if [ -f "$target" ] && [ "$(stat -c %s "$target")" = "$size" ] \
      && printf '%s  %s\n' "$sha" "$target" | sha256sum --check --status; then
    continue
  fi
  rm -f "$target" "$target.part"
  curl --globoff --fail --silent --show-error --location \
    --retry 5 --retry-delay 3 --retry-all-errors --max-time 600 --max-filesize 20000000 \
    --user-agent "$UA" --output "$target.part" "$url"
  mv "$target.part" "$target"
  echo "fetched small file $name ($(stat -c %s "$target") bytes)"
done 3< "$SMALL_TSV"
python3 -I "$PY" check-small --table "$SMALL_TSV" --dir "$SMALL_DIR"

# 2. The committed plan must be the deterministic selection.
python3 -I "$PY" check-plan --database "$SMALL_DIR/database.json" --plan "$PLAN"

# 3. Resumable per-segment fetch.
fetch_one() {
  local seg="$1" size="$2"
  local target="$RLOG_DIR/$seg/rlog.zst"
  mkdir -p "$(dirname "$target")"
  if [ -f "$target.part" ]; then
    local have
    have="$(stat -c %s "$target.part")"
    if [ "$have" = "$size" ]; then
      mv "$target.part" "$target"
      return 0
    fi
    [ "$have" -lt "$size" ] || rm -f "$target.part"
  fi
  if curl --globoff --fail --silent --show-error --location -C - \
      --retry 10 --retry-delay 5 --retry-all-errors \
      --speed-limit 1024 --speed-time 120 \
      --max-filesize "$((size + 4096))" \
      --user-agent "$UA" --output "$target.part" "$SEG_BASE/$seg/rlog.zst"; then
    local got
    got="$(stat -c %s "$target.part" 2>/dev/null || echo 0)"
    if [ "$got" = "$size" ]; then
      mv "$target.part" "$target"
      return 0
    fi
    echo "wrong_length seg=$seg got=$got expected=$size"
    [ "$got" -lt "$size" ] || rm -f "$target.part"
  else
    echo "fetch_failed seg=$seg (partial kept for resume)"
  fi
  return 0
}
export -f fetch_one
export RLOG_DIR SEG_BASE UA

ok=0
for round in $(seq 1 "$MAX_ROUNDS"); do
  pending="$(python3 -I "$PY" pending --plan "$PLAN" --downloads "$DOWNLOAD_DIR" --count)"
  echo "[$(date -Is)] round=$round pending_segments=$pending"
  if [ "$pending" != "0" ]; then
    python3 -I "$PY" pending --plan "$PLAN" --downloads "$DOWNLOAD_DIR" \
      | xargs -r -P "$PARALLEL" -n 2 bash -c 'fetch_one "$@"' _
  fi
  set +e
  python3 -I "$PY" validate --plan "$PLAN" --downloads "$DOWNLOAD_DIR" \
    --summary "$DOWNLOAD_DIR/download_summary.json"
  rc=$?
  set -e
  if [ "$rc" = 0 ]; then
    ok=1
    break
  fi
  if [ "$rc" != 3 ]; then
    echo "FATAL: validation failed (rc=$rc)" >&2
    exit 1
  fi
  sleep $((round * 15))
done
[ "$ok" = 1 ] || { echo "FATAL: rlogs still missing or invalid after $MAX_ROUNDS rounds" >&2; exit 1; }

echo "download_bytes_on_disk=$(du -sb "$DOWNLOAD_DIR" | cut -f1)"
echo "[$(date -Is)] download done dataset=$DATASET_ID"
