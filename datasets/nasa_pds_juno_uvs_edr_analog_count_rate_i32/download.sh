#!/usr/bin/env bash
# Download the analog count-rate tables of the 69 pinned Juno UVS perijove
# observation EDR products (UVS_ENG_<sclk>_<yyyyddd>_PnnOBS_V01, PDS
# Atmospheres Node volume jnouvs_2001, JNO-J-UVS-2-EDR-V1.0).  Anonymous HTTPS.
#
# The FITS products are 0.2-1.0 GB each and are NEVER downloaded whole.  For
# each product (files.tsv) this script fetches
#   * the detached PDS3 label (.LBL, ~227 KB), promoted only at the pinned
#     byte size and SHA-256 and only if its ^ANALOG_COUNT_RATE_HEADER/TABLE
#     pointers, ROWS, ROW_BYTES and column names equal the pinned values;
#   * one HTTP byte range of the .FIT: the 2880-byte FITS header record of the
#     'Analog Count Rates' BINTABLE extension plus its ROWS*12 data bytes,
#     i.e. bytes [(analog_header_record-1)*2880, (analog_table_record-1)*2880
#     + ROWS*12).  Each range must come back as HTTP 206 (--max-filesize stops
#     a server that ignores the range from sending a whole product); partial
#     .part files resume from their current size.  A slice is promoted only at
#     the pinned size and after uvs_edr.py check-slice has validated the FITS
#     header (XTENSION BINTABLE, NAXIS1 12, NAXIS2 ROWS, TTYPE/TFORM D,J, no
#     TZERO/TSCAL), the SCLK_TIME cadence and origin, and (for 9 products) the
#     table SHA-256 pinned from authoring-time probes.
# Finally every label and slice is re-checked and slices.sha256 is written.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in
  /*) DATA_ROOT="$DATA_DIR" ;;
  *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;;
esac
DATASET_ID="nasa_pds_juno_uvs_edr_analog_count_rate_i32"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
INVENTORY="$RECIPE_DIR/files.tsv"
PY="$RECIPE_DIR/scripts/uvs_edr.py"
BASE_URL="https://pds-atmospheres.nmsu.edu/PDS/data/jnouvs_2001/DATA"
UA="openzl-public-datasets-juno-uvs/1.0"
MAX_ATTEMPTS=8
RECORD=2880

mkdir -p "$DOWNLOAD_DIR/lbl" "$DOWNLOAD_DIR/slices" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

python3 -I "$RECIPE_DIR/scripts/selftest_uvs.py"

CURL=(curl --fail --silent --show-error --location --retry 5 --retry-delay 5 --retry-all-errors
      --connect-timeout 30 --speed-limit 1024 --speed-time 120 --user-agent "$UA")

# Liveness: one-byte range GET of the first product's analog header record must return 'X' (XTENSION).
first_dir="$(awk -F'\t' 'NR==2 {print $1}' "$INVENTORY")"
first="$(awk -F'\t' 'NR==2 {print $2}' "$INVENTORY")"
first_hrec="$(awk -F'\t' 'NR==2 {print $4}' "$INVENTORY")"
off=$(( (first_hrec - 1) * RECORD ))
probe="$("${CURL[@]}" --max-time 60 --range "$off-$off" "$BASE_URL/$first_dir/$first.FIT")"
if [ "$probe" != "X" ]; then
  echo "FATAL: liveness probe did not return the FITS extension header byte (got '$probe')" >&2
  exit 1
fi
echo "liveness ok ($first byte $off)"

fetch_label() {
  local dir="$1" product="$2" final="$DOWNLOAD_DIR/lbl/$2.LBL"
  if [ -f "$final" ] && python3 -I "$PY" check-label --inventory "$INVENTORY" --label "$final" --product "$product" >/dev/null 2>&1; then
    return 0
  fi
  rm -f "$final"
  "${CURL[@]}" --continue-at - --output "$final.part" "$BASE_URL/$dir/$product.LBL"
  mv "$final.part" "$final"
  if ! python3 -I "$PY" check-label --inventory "$INVENTORY" --label "$final" --product "$product"; then
    rm -f "$final"
    echo "FATAL: label $product failed validation" >&2
    return 1
  fi
}

fetch_slice() {
  local dir="$1" product="$2" hrec="$3" sbytes="$4"
  local final="$DOWNLOAD_DIR/slices/$product.analog.bin" part chunk start end have code attempt
  if [ -f "$final" ] && [ "$(stat -c %s "$final")" = "$sbytes" ]; then
    return 0
  fi
  part="$final.part"
  chunk="$final.chunk"
  start=$(( (hrec - 1) * RECORD ))
  end=$(( start + sbytes - 1 ))
  for attempt in $(seq 1 "$MAX_ATTEMPTS"); do
    have=0
    [ -f "$part" ] && have="$(stat -c %s "$part")"
    if [ "$have" -ge "$sbytes" ]; then
      break
    fi
    rm -f "$chunk"
    code="$("${CURL[@]}" --range "$(( start + have ))-$end" --max-filesize $(( sbytes - have + 4096 )) \
      --output "$chunk" --write-out '%{http_code}' "$BASE_URL/$dir/$product.FIT" || true)"
    if [ "$code" = "206" ] && [ -f "$chunk" ] && [ "$(( have + $(stat -c %s "$chunk") ))" -le "$sbytes" ]; then
      cat "$chunk" >> "$part"
    else
      echo "attempt $attempt for $product returned http=$code; retrying"
      sleep 5
    fi
    rm -f "$chunk"
  done
  have=0
  [ -f "$part" ] && have="$(stat -c %s "$part")"
  if [ "$have" != "$sbytes" ]; then
    rm -f "$part"
    echo "FATAL: slice $product has $have bytes, expected $sbytes" >&2
    return 1
  fi
  if ! python3 -I "$PY" check-slice --inventory "$INVENTORY" --slice "$part" --product "$product"; then
    rm -f "$part"
    echo "FATAL: slice $product failed semantic validation" >&2
    return 1
  fi
  mv "$part" "$final"
}

n=0
while IFS=$'\t' read -r orbit product pj hrec trec rows sbytes lbytes lsha md5 t0 t1 probe_sha <&3; do
  n=$(( n + 1 ))
  fetch_label "$orbit" "$product"
  fetch_slice "$orbit" "$product" "$hrec" "$sbytes"
  echo "[$(date -Is)] ok $n $product rows=$rows slice_bytes=$sbytes"
done 3< <(tail -n +2 "$INVENTORY")

python3 -I "$PY" check-downloads --inventory "$INVENTORY" --downloads "$DOWNLOAD_DIR"
echo "total_bytes=$(du -sb "$DOWNLOAD_DIR" | cut -f1)"
echo "[$(date -Is)] download done dataset=$DATASET_ID products=$n"
