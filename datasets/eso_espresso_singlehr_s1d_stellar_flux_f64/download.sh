#!/usr/bin/env bash
# Fetch, for every pinned ESPRESSO singleHR S1D product in products.tsv, only
#   1. the FITS headers (bytes 0 .. data_start-1: primary header + SPECTRUM BINTABLE header),
#      which must match the sha256 pinned at discovery time, and
#   2. the contiguous FLUX+ERR byte span of the single table row
#      [data_start + 443262*8, data_start + 3*443262*8), i.e. 7,092,192 bytes,
# using HTTP byte ranges against the anonymous ESO dataportal. The WAVE, SNR, QUAL and
# CONTRIB columns (about 60% of each 17.8 MB file) are never fetched.
# Every request is made by curl; scripts/espresso_s1d.py only parses local bytes.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="eso_espresso_singlehr_s1d_stellar_flux_f64"
PRODUCTS_TSV="${PRODUCTS_TSV:-$RECIPE_DIR/products.tsv}"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
HELPER="$RECIPE_DIR/scripts/espresso_s1d.py"
BASE_URL="https://dataportal.eso.org/dataPortal/file"
UA="openzl-public-datasets-eso-espresso-s1d/1.0"
EXPECTED_PRODUCTS=79
COL_BYTES=$((443262 * 8))
SPAN_BYTES=$((2 * COL_BYTES))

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

# range_get URL START END OUT TOTAL : append bytes START..END (inclusive) to OUT, resuming
# from OUT's current size. Every response must be 206 with the exact Content-Range and the
# pinned total file size.
range_get() {
  local url="$1" start="$2" end="$3" out="$4" total="$5"
  local want=$((end - start + 1))
  local attempt have from code cr chunk="$out.chunk" hdr="$out.hdr"
  for attempt in 1 2 3 4 5 6 7 8; do
    have=0
    [ -f "$out" ] && have="$(wc -c < "$out" | tr -d ' ')"
    if [ "$have" -eq "$want" ]; then return 0; fi
    if [ "$have" -gt "$want" ]; then rm -f "$out"; have=0; fi
    from=$((start + have))
    rm -f "$chunk" "$hdr"
    code="$(curl --silent --show-error --location \
      --retry 5 --retry-delay 5 --retry-all-errors \
      --connect-timeout 30 --speed-limit 1024 --speed-time 120 \
      --max-filesize "$((want + 65536))" --user-agent "$UA" \
      --range "$from-$end" --dump-header "$hdr" --output "$chunk" \
      --write-out '%{http_code}' "$url")" || code="curl-error"
    # Status and Content-Range of the last response block (after any redirect).
    local status_line="" cr=""
    if [ -f "$hdr" ]; then
      status_line="$(tr -d '\r' < "$hdr" | awk '/^HTTP\// {s=$2} END {print s}')"
      cr="$(tr -d '\r' < "$hdr" | awk 'tolower($1)=="content-range:" {c=$3} /^HTTP\// {c=""} END {print c}')"
    fi
    if [ "$code" != "curl-error" ] && [ "$code" != "206" ]; then
      echo "range request answered with HTTP $code: $url $from-$end" >&2
      rm -f "$chunk" "$hdr"
      return 1
    fi
    if [ "$status_line" = "206" ] && [ "$cr" != "$from-$end/$total" ]; then
      echo "unexpected Content-Range '$cr' (wanted $from-$end/$total): $url" >&2
      rm -f "$chunk" "$hdr"
      return 1
    fi
    # Keep what arrived (also after a stalled transfer) only if it was a correct 206 body.
    if [ "$status_line" = "206" ] && [ -s "$chunk" ]; then cat "$chunk" >> "$out"; fi
    rm -f "$chunk" "$hdr"
    sleep $((attempt * 3))
  done
  have="$(wc -c < "$out" 2>/dev/null | tr -d ' ' || echo 0)"
  [ "$have" -eq "$want" ] || { echo "incomplete range $have/$want: $url" >&2; return 1; }
}

check_cached() {
  local pdir="$1" header_sha="$2"
  [ -f "$pdir/product.json" ] && [ -f "$pdir/header.fits" ] && [ -f "$pdir/flux_err.be" ] || return 1
  [ "$(sha256sum "$pdir/header.fits" | cut -d' ' -f1)" = "$header_sha" ] || return 1
  [ "$(wc -c < "$pdir/flux_err.be" | tr -d ' ')" = "$SPAN_BYTES" ] || return 1
  local want_span
  want_span="$(python3 -I -c 'import json,sys; print(json.load(open(sys.argv[1]))["span_sha256"])' "$pdir/product.json")" || return 1
  [ "$(sha256sum "$pdir/flux_err.be" | cut -d' ' -f1)" = "$want_span" ]
}

process_product() {
  local dp_id="$1" origfile="$2" data_start="$3" file_bytes="$4" header_sha="$5"
  local safe="${dp_id//:/-}"
  local pdir="$DOWNLOAD_DIR/products/$safe"
  local url="$BASE_URL/$dp_id"
  mkdir -p "$pdir"
  if [ "${FORCE_DOWNLOAD:-0}" != "1" ] && check_cached "$pdir" "$header_sha"; then
    touch "$STATE_DIR/cached/$safe"
    return 0
  fi
  rm -f "$pdir/product.json"
  local attempt
  for attempt in 1 2 3; do
    # 1. headers
    if [ ! -f "$pdir/header.fits" ] || [ "$(sha256sum "$pdir/header.fits" | cut -d' ' -f1)" != "$header_sha" ]; then
      rm -f "$pdir/header.fits" "$pdir/header.fits.part"
      if ! range_get "$url" 0 "$((data_start - 1))" "$pdir/header.fits.part" "$file_bytes"; then
        rm -f "$pdir/header.fits.part"; sleep $((attempt * 10)); continue
      fi
      if [ "$(sha256sum "$pdir/header.fits.part" | cut -d' ' -f1)" != "$header_sha" ]; then
        echo "header sha256 differs from pin: $dp_id" >&2
        rm -f "$pdir/header.fits.part"; sleep $((attempt * 10)); continue
      fi
      mv "$pdir/header.fits.part" "$pdir/header.fits"
    fi
    local status
    status="$(python3 -I "$HELPER" header --expect-origfile "$origfile" "$pdir/header.fits")"
    case "$status" in
      "OK $data_start $file_bytes "*) ;;
      *) echo "header validation failed for $dp_id: $status" >&2; rm -f "$pdir/header.fits"; break ;;
    esac
    # 2. FLUX+ERR span (resumable .part)
    local s=$((data_start + COL_BYTES))
    local e=$((data_start + 3 * COL_BYTES - 1))
    if ! range_get "$url" "$s" "$e" "$pdir/flux_err.be.part" "$file_bytes"; then
      sleep $((attempt * 10)); continue
    fi
    if ! python3 -I "$HELPER" check-span "$pdir/flux_err.be.part" > "$pdir/span_check.json"; then
      echo "span validation failed for $dp_id" >&2
      rm -f "$pdir/flux_err.be.part"; break
    fi
    mv "$pdir/flux_err.be.part" "$pdir/flux_err.be"
    local span_sha
    span_sha="$(sha256sum "$pdir/flux_err.be" | cut -d' ' -f1)"
    printf '{"dp_id": "%s", "origfile": "%s", "url": "%s", "data_start": %s, "file_bytes": %s, "span_start": %s, "span_end_inclusive": %s, "header_sha256": "%s", "span_sha256": "%s", "fetched_at": "%s"}\n' \
      "$dp_id" "$origfile" "$url" "$data_start" "$file_bytes" "$s" "$e" "$header_sha" "$span_sha" "$(date -Is)" \
      > "$pdir/product.json"
    touch "$STATE_DIR/fetched/$safe"
    return 0
  done
  echo "$dp_id" > "$STATE_DIR/failed/$safe"
  return 0
}

# ESO asks users to stay at or below five concurrent downloads.
PARALLEL="${PARALLEL:-3}"
if [ "$PARALLEL" -gt 5 ] || [ "$PARALLEL" -lt 1 ]; then
  echo "FATAL: PARALLEL must be between 1 and 5 (ESO concurrency guidance)" >&2
  exit 1
fi
STATE_DIR="$DOWNLOAD_DIR/run_state"
rm -rf "$STATE_DIR"
mkdir -p "$STATE_DIR/fetched" "$STATE_DIR/cached" "$STATE_DIR/failed"
export -f range_get check_cached process_product
export DOWNLOAD_DIR HELPER BASE_URL UA STATE_DIR COL_BYTES SPAN_BYTES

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

# columns: 1 dp_id, 2 origfile, 13 data_start, 14 file_bytes, 15 header_sha256
tail -n +2 "$PRODUCTS_TSV" | grep . | awk -F'\t' '{print $1, $2, $13, $14, $15}' \
  | xargs -P "$PARALLEL" -L 1 bash -c 'process_product "$0" "$1" "$2" "$3" "$4"'

touch "$STATE_DIR/stop"
wait "$progress_pid" 2>/dev/null || true
fetched="$(ls "$STATE_DIR/fetched" | wc -l)"
cached="$(ls "$STATE_DIR/cached" | wc -l)"
nfailed="$(ls "$STATE_DIR/failed" | wc -l)"
echo "[$(date -Is)] summary fetched=$fetched cached=$cached failed=$nfailed bytes=$(du -sb "$DOWNLOAD_DIR" | cut -f1)"
if [ "$nfailed" -gt 0 ]; then
  cat "$STATE_DIR"/failed/* | sed 's/^/FAILED /' >&2
  echo "FATAL: $nfailed products could not be fetched or failed validation; rerun to resume" >&2
  exit 1
fi
if [ $((fetched + cached)) != "$n_products" ]; then
  echo "FATAL: completed $((fetched + cached)) of $n_products products" >&2
  exit 1
fi
echo "[$(date -Is)] download done dataset=$DATASET_ID"
