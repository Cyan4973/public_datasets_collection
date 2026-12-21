#!/usr/bin/env bash
# Fetch a fixed 3,000,000-byte gzip prefix of each pinned XRISM Resolve
# pulse-record event file (sources.tsv) from the HEASARC XRISM archive and
# reject prefixes that are not a gzip'd XRISM/RESOLVE FITS EVENTS table with at
# least N_KEEP keepable complete rows.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATASET_ID="heasarc_xrism_resolve_pulse_record_adc_i16"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
DL_DIR="$DATA_ROOT/downloads/$DATASET_ID"
mkdir -p "$LOG_DIR" "$DL_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1

BASE="https://heasarc.gsfc.nasa.gov/FTP/xrism/data/obs"
PREFIX_BYTES=3000000
N_KEEP=800
SOURCES="$RECIPE_DIR/sources.tsv"
PY="python3 -I -B $RECIPE_DIR/scripts/xrism_pxpr.py"
UA="openzl-public-datasets/1.0 (numeric dataset collection)"

echo "[$(date -Is)] download start dataset=$DATASET_ID prefix_bytes=$PREFIX_BYTES n_keep=$N_KEEP"
[[ -s "$SOURCES" ]] || { echo "FATAL: missing $SOURCES"; exit 1; }

n=0; fail=0
while IFS=$'\t' read -r obsid obs_path file size_bytes last_modified; do
  [[ "$obsid" == "obsid" ]] && continue
  n=$((n + 1))
  url="$BASE/$obs_path/resolve/event_uf/$file"
  out="$DL_DIR/${obsid}_pxpr_prefix.evt.gz"
  part="$out.part"
  hdrs="$DL_DIR/${obsid}.headers"
  if [[ -s "$out" && "$(wc -c < "$out")" -eq "$PREFIX_BYTES" ]] && $PY check "$out" "$N_KEEP" > /dev/null; then
    echo "cache_hit obsid=$obsid"
    continue
  fi
  # 3 MB ranged prefix per file: no partial-file resume needed (curl cannot combine
  # -C with -r); --retry restarts the range and truncates the .part file.
  rm -f "$part" "$hdrs"
  if ! curl --globoff -fsSL --retry 10 --retry-delay 5 --retry-all-errors \
        --speed-limit 1024 --speed-time 120 -A "$UA" -D "$hdrs" \
        -r "0-$((PREFIX_BYTES - 1))" -o "$part" "$url"; then
    echo "ERROR: transfer failed obsid=$obsid url=$url"; rm -f "$part"; fail=$((fail + 1)); continue
  fi
  # Upstream must still be the pinned object: Content-Range total == pinned size.
  total="$(tr -d '\r' < "$hdrs" | sed -n 's#^[Cc]ontent-[Rr]ange: bytes [0-9]*-[0-9]*/\([0-9]*\)$#\1#p' | tail -1)"
  if [[ "$total" != "$size_bytes" ]]; then
    echo "ERROR: obsid=$obsid Content-Range total '$total' != pinned size $size_bytes (server ignored Range or file reprocessed; re-run discover.sh)"
    rm -f "$part"; fail=$((fail + 1)); continue
  fi
  got="$(wc -c < "$part")"
  if [[ "$got" -ne "$PREFIX_BYTES" ]]; then
    echo "ERROR: obsid=$obsid got $got bytes, expected $PREFIX_BYTES"; rm -f "$part"; fail=$((fail + 1)); continue
  fi
  if ! $PY check "$part" "$N_KEEP"; then
    echo "ERROR: obsid=$obsid prefix failed semantic validation"; rm -f "$part"; fail=$((fail + 1)); continue
  fi
  mv "$part" "$out"
  echo "downloaded obsid=$obsid bytes=$got"
done < "$SOURCES"

if (( fail > 0 )); then
  echo "FATAL: $fail of $n prefixes failed"; exit 1
fi
( cd "$DL_DIR" && sha256sum ./*_pxpr_prefix.evt.gz | sed 's#  \./#  #' > SHA256SUMS )
echo "[$(date -Is)] download done dataset=$DATASET_ID files=$n bytes=$((n * PREFIX_BYTES))"
