#!/usr/bin/env bash
# Fetch the pinned bGeigie Nano drive logs listed in sources.tsv from the
# public Safecast import bucket and validate exact size and MD5 (= API md5sum
# = S3 ETag).  Resumable: completed files are kept, partial files resume.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="safecast_bgeigie_nano_cpm_u8"
OUT_DIR="$DATA_ROOT/downloads/$DATASET_ID/logs"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
SOURCES="$RECIPE_DIR/sources.tsv"
S3_PREFIX="https://safecastapi-imports-production-us-west-2.s3.amazonaws.com/uploads/bgeigie_import/source/"
UA="openzl-public-datasets-safecast-download/1.0"

mkdir -p "$OUT_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

expected_count="$(tail -n +2 "$SOURCES" | grep -c .)"
expected_bytes="$(tail -n +2 "$SOURCES" | awk -F'\t' '{s+=$4} END {printf "%d", s}')"
echo "pinned logs=$expected_count bytes=$expected_bytes"

md5_ok() { [[ "$(md5sum "$1" | awk '{print $1}')" == "$2" ]]; }

count=0
bytes=0
fetched=0
while IFS=$'\t' read -r import_id md5 lines_count size_bytes created_date fw url; do
  [[ "$import_id" != "import_id" ]] || continue
  [[ "$url" == "$S3_PREFIX$import_id/"* ]] || { echo "unexpected url for $import_id: $url" >&2; exit 1; }
  target="$OUT_DIR/$import_id.log"
  if [[ -f "$target" ]] && [[ "$(stat -c %s "$target")" == "$size_bytes" ]] && md5_ok "$target" "$md5"; then
    :
  else
    rm -f "$target"
    ok=0
    for attempt in 1 2 3; do
      if [[ -f "$target.part" ]] && [[ "$(stat -c %s "$target.part")" -ge "$size_bytes" ]]; then
        rm -f "$target.part"
      fi
      if [[ "$size_bytes" -gt 0 && -f "$target.part" && "$(stat -c %s "$target.part")" -eq 0 ]]; then
        rm -f "$target.part"
      fi
      curl --globoff --fail --silent --show-error --location -C - \
        --retry 10 --retry-delay 5 --retry-all-errors \
        --speed-limit 1024 --speed-time 120 \
        --user-agent "$UA" --output "$target.part" "$url" || true
      if [[ -f "$target.part" ]] && [[ "$(stat -c %s "$target.part")" == "$size_bytes" ]] \
         && md5_ok "$target.part" "$md5"; then
        mv "$target.part" "$target"
        ok=1
        break
      fi
      echo "retry import=$import_id attempt=$attempt (size or md5 mismatch)"
      rm -f "$target.part"
      sleep 5
    done
    [[ "$ok" == 1 ]] || { echo "failed to fetch valid payload for import $import_id" >&2; exit 1; }
    fetched=$((fetched + 1))
    sleep 0.2
  fi
  # semantic check: a bGeigie Nano log must contain $BNRDD sentences
  grep -q -a '^\$BNRDD,' "$target" || { echo "no \$BNRDD sentence in $target" >&2; exit 1; }
  count=$((count + 1))
  bytes=$((bytes + size_bytes))
  if (( count % 100 == 0 )); then
    echo "[$(date -Is)] progress logs=$count/$expected_count bytes=$bytes fetched_this_run=$fetched"
  fi
done < "$SOURCES"

[[ "$count" == "$expected_count" ]] || { echo "count mismatch $count != $expected_count" >&2; exit 1; }
[[ "$bytes" == "$expected_bytes" ]] || { echo "byte mismatch $bytes != $expected_bytes" >&2; exit 1; }
echo "[$(date -Is)] download done dataset=$DATASET_ID logs=$count bytes=$bytes fetched_this_run=$fetched"
