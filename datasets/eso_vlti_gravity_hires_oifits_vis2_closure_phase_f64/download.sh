#!/usr/bin/env bash
# Fetch, for every pinned GRAVITY HIGH-resolution calibrated single-field product in
# products.tsv, only the OI_VIS2 and OI_T3 GRAVITY_SC binary-table extensions, using
# HTTP byte ranges against the anonymous ESO dataportal. The FITS header walk is
# driven by scripts/gravity_oifits.py (parsing only); every request is made by curl.
#
# Per product: one 384 KiB prefix (primary header + small leading tables), one
# header-sized range per target extension, and the two exact extensions
# (header + 2880-padded data). The OI_VIS SC table and the trailing
# IMAGING_DATA_ACQ image (most of each file) are never fetched.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="eso_vlti_gravity_hires_oifits_vis2_closure_phase_f64"
PRODUCTS_TSV="${PRODUCTS_TSV:-$RECIPE_DIR/products.tsv}"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
HELPER="$RECIPE_DIR/scripts/gravity_oifits.py"
BASE_URL="https://dataportal.eso.org/dataPortal/file"
UA="openzl-public-datasets-eso-gravity-oifits/1.0"
EXPECTED_PRODUCTS=1591

mkdir -p "$DOWNLOAD_DIR/products" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID products=$PRODUCTS_TSV"

python3 -I "$HELPER" selftest >/dev/null

n_products="$(tail -n +2 "$PRODUCTS_TSV" | grep -c .)"
if [ "$PRODUCTS_TSV" = "$RECIPE_DIR/products.tsv" ] && [ "$n_products" != "$EXPECTED_PRODUCTS" ]; then
  echo "FATAL: products.tsv lists $n_products products, expected $EXPECTED_PRODUCTS" >&2
  exit 1
fi

# fetch_range URL START END OUT PDIR : exact byte range, must be answered with 206 + matching Content-Range
fetch_range() {
  local url="$1" start="$2" end="$3" out="$4" pdir="$5"
  local want=$((end - start + 1))
  local hdr="$out.headers"
  rm -f "$out.part" "$hdr"
  local code
  code="$(curl --fail --silent --show-error --location \
    --retry 6 --retry-delay 5 --retry-all-errors \
    --connect-timeout 30 --speed-limit 1024 --speed-time 120 \
    --max-filesize "$((want + 4096))" --user-agent "$UA" \
    --range "$start-$end" --dump-header "$hdr" --output "$out.part" \
    --write-out '%{http_code}' "$url")" || { rm -f "$out.part" "$hdr"; return 1; }
  if [ "$code" != "206" ]; then
    echo "range request answered with HTTP $code: $url $start-$end" >&2
    rm -f "$out.part" "$hdr"
    return 1
  fi
  local cr
  cr="$(tr -d '\r' < "$hdr" | awk 'tolower($1)=="content-range:" {print $3}' | tail -n 1)"
  local cr_range="${cr%/*}" cr_total="${cr#*/}"
  if [ "$cr_range" != "$start-$end" ] || ! [[ "$cr_total" =~ ^[0-9]+$ ]]; then
    echo "unexpected Content-Range '$cr' for $start-$end: $url" >&2
    rm -f "$out.part" "$hdr"
    return 1
  fi
  local got
  got="$(wc -c < "$out.part" | tr -d ' ')"
  if [ "$got" != "$want" ]; then
    echo "short range body $got != $want: $url" >&2
    rm -f "$out.part" "$hdr"
    return 1
  fi
  if [ -f "$pdir/total_bytes" ]; then
    if [ "$(cat "$pdir/total_bytes")" != "$cr_total" ]; then
      echo "remote file size changed during walk: $url" >&2
      rm -f "$out.part" "$hdr"
      return 1
    fi
  else
    echo "$cr_total" > "$pdir/total_bytes"
  fi
  rm -f "$hdr"
  mv "$out.part" "$out"
}

fetch_product() {
  local dp_id="$1" origfile="$2" pdir="$3"
  local url="$BASE_URL/$dp_id"
  local steps=0 action start end name
  while :; do
    steps=$((steps + 1))
    if [ "$steps" -gt 40 ]; then
      echo "header walk did not converge for $dp_id" >&2
      return 1
    fi
    action="$(python3 -I "$HELPER" plan "$pdir")" || return 1
    read -r verb start end name <<< "$action"
    case "$verb" in
      DONE) break ;;
      FETCH)
        # The first FETCH (seg_0.bin) also records the remote size from Content-Range;
        # every GRAVITY HIGH product is several MB, far larger than the 384 KiB prefix.
        fetch_range "$url" "$start" "$end" "$pdir/$name" "$pdir" || return 1
        ;;
      *) echo "unexpected plan output: $action" >&2; return 1 ;;
    esac
  done
  python3 -I "$HELPER" finalize "$pdir" "$dp_id" "$origfile"
}

process_product() {
  local dp_id="$1" origfile="$2"
  local safe="${dp_id//:/-}"
  local pdir="$DOWNLOAD_DIR/products/$safe"
  mkdir -p "$pdir"
  if [ -f "$pdir/product.json" ] && [ "${FORCE_DOWNLOAD:-0}" != "1" ]; then
    if python3 -I "$HELPER" check "$pdir" "$dp_id" "$origfile"; then
      touch "$STATE_DIR/cached/$safe"
      return 0
    fi
    echo "cached product failed validation, refetching: $dp_id"
  fi
  local attempt
  for attempt in 1 2 3; do
    rm -rf "$pdir"
    mkdir -p "$pdir"
    if fetch_product "$dp_id" "$origfile" "$pdir"; then
      touch "$STATE_DIR/fetched/$safe"
      return 0
    fi
    echo "attempt $attempt failed for $dp_id" >&2
    sleep $((attempt * 10))
  done
  rm -rf "$pdir"
  echo "$dp_id" > "$STATE_DIR/failed/$safe"
  return 0
}

# Bounded parallelism: ESO asks users to stay at or below five concurrent downloads.
PARALLEL="${PARALLEL:-4}"
if [ "$PARALLEL" -gt 5 ] || [ "$PARALLEL" -lt 1 ]; then
  echo "FATAL: PARALLEL must be between 1 and 5 (ESO concurrency guidance)" >&2
  exit 1
fi
STATE_DIR="$DOWNLOAD_DIR/run_state"
rm -rf "$STATE_DIR"
mkdir -p "$STATE_DIR/fetched" "$STATE_DIR/cached" "$STATE_DIR/failed"
export -f fetch_range fetch_product process_product
export DOWNLOAD_DIR HELPER BASE_URL UA STATE_DIR

(
  while :; do
    for _tick in $(seq 60); do
      [ -f "$STATE_DIR/stop" ] && exit 0
      sleep 5
    done
    echo "[$(date -Is)] progress fetched=$(ls "$STATE_DIR/fetched" | wc -l) cached=$(ls "$STATE_DIR/cached" | wc -l) failed=$(ls "$STATE_DIR/failed" | wc -l) bytes=$(du -sb "$DOWNLOAD_DIR" | cut -f1)"
  done
) &
progress_pid=$!
trap 'touch "$STATE_DIR/stop"; wait "$progress_pid" 2>/dev/null || true' EXIT

tail -n +2 "$PRODUCTS_TSV" | cut -f1,2 | grep . \
  | xargs -P "$PARALLEL" -L 1 bash -c 'process_product "$0" "$1"'

touch "$STATE_DIR/stop"
wait "$progress_pid" 2>/dev/null || true
fetched="$(ls "$STATE_DIR/fetched" | wc -l)"
cached="$(ls "$STATE_DIR/cached" | wc -l)"
nfailed="$(ls "$STATE_DIR/failed" | wc -l)"
echo "[$(date -Is)] summary fetched=$fetched cached=$cached failed=$nfailed bytes=$(du -sb "$DOWNLOAD_DIR" | cut -f1)"
if [ "$nfailed" -gt 0 ]; then
  cat "$STATE_DIR"/failed/* | sed 's/^/FAILED /' >&2
  echo "FATAL: $nfailed products could not be fetched; rerun to resume" >&2
  exit 1
fi
if [ $((fetched + cached)) != "$n_products" ]; then
  echo "FATAL: completed $((fetched + cached)) of $n_products products" >&2
  exit 1
fi
echo "[$(date -Is)] download done dataset=$DATASET_ID"
