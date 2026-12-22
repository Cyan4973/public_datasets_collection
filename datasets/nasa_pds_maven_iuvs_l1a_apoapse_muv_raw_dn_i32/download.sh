#!/usr/bin/env bash
# Download the primary HDUs of the pinned MAVEN IUVS Level-1A apoapse MUV
# observation files (NASA PDS Atmospheres Node, PDS4 bundle iuvs_raw_bundle,
# collection l1a/disk, product version v13_r01).  Anonymous HTTPS.
#
# The FITS files are ~10 MB each, mostly geometry/engineering binary tables;
# they are NEVER downloaded whole.  For each product listed in files.tsv this
# script fetches
#   * the PDS4 label <stem>.xml (~74 KB), promoted only at the pinned size and
#     SHA-256 and only if it describes the same primary array (file_name,
#     SignedMSB4, axes Time/Line/Sample = NAXIS3/133/15, offsets);
#   * one HTTP byte range of the .fits: bytes [0, header_bytes + 4*N), i.e.
#     the 2880-byte primary header plus the N = NAXIS3*133*15 big-endian
#     int32 DN values (the FITS block padding is not fetched).  Each range
#     must come back as HTTP 206 (--max-filesize stops a server that ignores
#     the range from sending a whole file); partial .part files resume from
#     their current size.  A slice is promoted only at the pinned size, with
#     the pinned header SHA-256, and after iuvs_l1a.py check-slice has
#     re-validated every regime card (XUV, BIN_TBL, NAXISn, INT_TIME,
#     MCP_VOLT, N_FILL, BLANK, SPA/SPE binning, FILENAME).
# Finally every label and slice is re-checked and slices.sha256 is written.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in
  /*) DATA_ROOT="$DATA_DIR" ;;
  *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;;
esac
DATASET_ID="nasa_pds_maven_iuvs_l1a_apoapse_muv_raw_dn_i32"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
INVENTORY="$RECIPE_DIR/files.tsv"
PY="$RECIPE_DIR/scripts/iuvs_l1a.py"
BASE_URL="https://pds-atmospheres.nmsu.edu/PDS/data/PDS4/MAVEN/iuvs_raw_bundle/l1a/disk"
UA="openzl-public-datasets-maven-iuvs/1.0"
MAX_ATTEMPTS=8

mkdir -p "$DOWNLOAD_DIR/labels" "$DOWNLOAD_DIR/slices" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

python3 -I "$RECIPE_DIR/scripts/selftest_iuvs.py"

CURL=(curl --fail --silent --show-error --location --retry 5 --retry-delay 5 --retry-all-errors
      --connect-timeout 30 --speed-limit 1024 --speed-time 120 --user-agent "$UA")

# Liveness: one-byte range GET of the first product must return 'S' (SIMPLE).
first_dir="$(awk -F'\t' 'NR==2 {print $1}' "$INVENTORY")"
first="$(awk -F'\t' 'NR==2 {print $2}' "$INVENTORY")"
probe="$("${CURL[@]}" --max-time 60 --range 0-0 "$BASE_URL/$first_dir/${first}_v13_r01.fits")"
if [ "$probe" != "S" ]; then
  echo "FATAL: liveness probe did not return the FITS 'SIMPLE' byte (got '$probe')" >&2
  exit 1
fi
echo "liveness ok ($first)"

fetch_label() {
  local dir="$1" stem="$2" final="$DOWNLOAD_DIR/labels/$2.xml"
  if [ -f "$final" ] && python3 -I "$PY" check-label --inventory "$INVENTORY" --label "$final" --stem "$stem" >/dev/null 2>&1; then
    return 0
  fi
  rm -f "$final" "$final.part"
  "${CURL[@]}" --output "$final.part" "$BASE_URL/$dir/$stem.xml"
  if ! python3 -I "$PY" check-label --inventory "$INVENTORY" --label "$final.part" --stem "$stem"; then
    rm -f "$final.part"
    echo "FATAL: label $stem failed validation" >&2
    return 1
  fi
  mv "$final.part" "$final"
}

fetch_slice() {
  local dir="$1" stem="$2" version="$3" sbytes="$4"
  local final="$DOWNLOAD_DIR/slices/$stem.primary.bin" part chunk have code attempt end
  if [ -f "$final" ] && [ "$(stat -c %s "$final")" = "$sbytes" ]; then
    return 0
  fi
  part="$final.part"
  chunk="$final.chunk"
  end=$(( sbytes - 1 ))
  for attempt in $(seq 1 "$MAX_ATTEMPTS"); do
    have=0
    [ -f "$part" ] && have="$(stat -c %s "$part")"
    if [ "$have" -ge "$sbytes" ]; then
      break
    fi
    rm -f "$chunk"
    code="$("${CURL[@]}" --range "$have-$end" --max-filesize $(( sbytes - have + 4096 )) \
      --output "$chunk" --write-out '%{http_code}' "$BASE_URL/$dir/${stem}_${version}.fits" || true)"
    if [ "$code" = "206" ] && [ -f "$chunk" ] && [ "$(( have + $(stat -c %s "$chunk") ))" -le "$sbytes" ]; then
      cat "$chunk" >> "$part"
    else
      echo "attempt $attempt for $stem returned http=$code; retrying"
      sleep 5
    fi
    rm -f "$chunk"
  done
  have=0
  [ -f "$part" ] && have="$(stat -c %s "$part")"
  if [ "$have" != "$sbytes" ]; then
    rm -f "$part"
    echo "FATAL: slice $stem has $have bytes, expected $sbytes" >&2
    return 1
  fi
  if ! python3 -I "$PY" check-slice --inventory "$INVENTORY" --slice "$part" --stem "$stem"; then
    rm -f "$part"
    echo "FATAL: slice $stem failed validation" >&2
    return 1
  fi
  mv "$part" "$final"
}

n=0
while IFS=$'\t' read -r month_dir stem version orbit capture naxis3 hbytes sbytes hsha lbytes lsha mir <&3; do
  n=$(( n + 1 ))
  fetch_label "$month_dir" "$stem"
  fetch_slice "$month_dir" "$stem" "$version" "$sbytes"
  echo "[$(date -Is)] ok $n $stem naxis3=$naxis3 slice_bytes=$sbytes"
done 3< <(tail -n +2 "$INVENTORY")

python3 -I "$PY" check-downloads --inventory "$INVENTORY" --downloads "$DOWNLOAD_DIR"
echo "total_bytes=$(du -sb "$DOWNLOAD_DIR" | cut -f1)"
echo "[$(date -Is)] download done dataset=$DATASET_ID products=$n"
