#!/usr/bin/env bash
# Fetch the 267 pinned XRISM Resolve cleaned event files (sources.tsv) from the
# HEASARC XRISM archive. Each file must match its pinned Content-Length (and
# Last-Modified when the server reports one) and must decode as a complete
# gzip'd XRISM/RESOLVE FITS file with exactly one PX_NORMAL EVENTS BINTABLE whose
# ITYPE column is 1B, >= 1000 rows, and every ITYPE <= 7.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATASET_ID="heasarc_xrism_resolve_cleaned_event_itype_grade_u8"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
DL_DIR="$DATA_ROOT/downloads/$DATASET_ID"
mkdir -p "$LOG_DIR" "$DL_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1

BASE="https://heasarc.gsfc.nasa.gov/FTP/xrism/data/obs"
SOURCES="$RECIPE_DIR/sources.tsv"
PY="python3 -I -B $RECIPE_DIR/scripts/xrism_cl.py"
UA="openzl-public-datasets/1.0 (numeric dataset collection)"

echo "[$(date -Is)] download start dataset=$DATASET_ID"
[[ -s "$SOURCES" ]] || { echo "FATAL: missing $SOURCES"; exit 1; }

n=0; fail=0; bytes=0
while IFS=$'\t' read -r obsid obs_path file size_bytes last_modified; do
  [[ "$obsid" == "obsid" ]] && continue
  n=$((n + 1))
  url="$BASE/$obs_path/resolve/event_cl/$file"
  out="$DL_DIR/$file"
  part="$out.part"
  hdrs="$DL_DIR/$obsid.headers"
  if [[ -s "$out" && "$(wc -c < "$out")" -eq "$size_bytes" ]] && $PY check "$out" "$obsid" > /dev/null; then
    echo "cache_hit obsid=$obsid"
    bytes=$((bytes + size_bytes))
    continue
  fi
  rm -f "$out"
  # A stale .part larger than the pinned size cannot be resumed.
  if [[ -f "$part" && "$(wc -c < "$part")" -ge "$size_bytes" ]]; then rm -f "$part"; fi
  if ! curl --globoff -fL -sS -C - --retry 10 --retry-delay 5 --retry-all-errors \
        --speed-limit 1024 --speed-time 120 -A "$UA" -D "$hdrs" -o "$part" "$url"; then
    echo "ERROR: transfer failed obsid=$obsid url=$url"; fail=$((fail + 1)); continue
  fi
  lm="$(tr -d '\r' < "$hdrs" | sed -n 's/^[Ll]ast-[Mm]odified: *//p' | tail -1)"
  if [[ -n "$lm" && "$lm" != "$last_modified" ]]; then
    echo "ERROR: obsid=$obsid Last-Modified '$lm' != pinned '$last_modified' (file reprocessed; re-run discover.sh)"
    rm -f "$part"; fail=$((fail + 1)); continue
  fi
  got="$(wc -c < "$part")"
  if [[ "$got" -ne "$size_bytes" ]]; then
    echo "ERROR: obsid=$obsid got $got bytes, pinned $size_bytes"; rm -f "$part"; fail=$((fail + 1)); continue
  fi
  if ! $PY check "$part" "$obsid"; then
    echo "ERROR: obsid=$obsid failed semantic validation"; rm -f "$part"; fail=$((fail + 1)); continue
  fi
  mv "$part" "$out"
  rm -f "$hdrs"
  bytes=$((bytes + got))
  echo "downloaded obsid=$obsid bytes=$got"
done < "$SOURCES"

if (( fail > 0 )); then
  echo "FATAL: $fail of $n files failed"; exit 1
fi
( cd "$DL_DIR" && sha256sum ./*_cl.evt.gz | sed 's#  \./#  #' > SHA256SUMS )
echo "[$(date -Is)] download done dataset=$DATASET_ID files=$n bytes=$bytes"
