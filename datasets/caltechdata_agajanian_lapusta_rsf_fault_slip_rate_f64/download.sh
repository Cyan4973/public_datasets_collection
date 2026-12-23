#!/usr/bin/env bash
# Fetch, by exact HTTP byte range, only the 39 stn_data/sliprate_data_stn_<k>.mat
# members (187.4 MB) of the single 9.6 GB zip64 supershear_transition.zip of
# CaltechDATA record 10.22002/0dxnv-ax608 (Agajanian & Lapusta 2025, CC0).
# The whole archive is never downloaded.
#
# 1. record JSON (API): license CC0, DOI, creators, archive size + md5 pinned.
# 2. archive tail (68,063 bytes = zip64 central directory + EOCD records): every
#    pinned member in scripts/selection.tsv (local header offset, range end,
#    sizes, CRC-32) must match the live central directory.
# 3. each member range [local header, next local header): HTTP 206 with exact
#    Content-Range, pinned ETag and Last-Modified, exact length; the member is
#    inflated and its CRC-32 / size checked before the .mat is kept.
set -euo pipefail
export PYTHONDONTWRITEBYTECODE=1

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in
  /*) DATA_ROOT="$DATA_DIR" ;;
  *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;;
esac
DATASET_ID="caltechdata_agajanian_lapusta_rsf_fault_slip_rate_f64"
DL="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
SELECTION="$RECIPE_DIR/scripts/selection.tsv"
ZIPCD="$RECIPE_DIR/scripts/zipcd.py"
API_URL="https://data.caltech.edu/api/records/0dxnv-ax608"
# Every request starts here: CaltechDATA answers 302 to a signed OSN S3 URL
# that expires after 60 s, so curl -L re-resolves it on each call and retry.
URL="https://data.caltech.edu/records/0dxnv-ax608/files/supershear_transition.zip?download=1"
TOTAL=9600978323
MD5="ae8cf84ba8a0ca392f18206a9ba67312"
ETAG='"b6f6eee183be9a565d56177d001fcf5d-1832"'
LAST_MODIFIED="Thu, 11 Dec 2025 17:31:07 GMT"
CD_START=9600910260
UA="openzl-public-datasets-caltechdata/1.0"
MAX_ATTEMPTS=10

mkdir -p "$DL/meta" "$DL/mat" "$DL/tmp" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

# --- 1. record metadata ------------------------------------------------------
for attempt in 1 2 3 4 5; do
  if curl -fsSL --user-agent "$UA" --retry 5 --retry-delay 5 --max-time 120 \
      --max-filesize 2000000 -o "$DL/meta/record.json.part" "$API_URL"; then
    mv "$DL/meta/record.json.part" "$DL/meta/record.json"; break
  fi
  echo "retry record attempt=$attempt"; sleep $((attempt * 5))
done
[ -s "$DL/meta/record.json" ] || { echo "FATAL: record JSON not fetched" >&2; exit 1; }
python3 -I "$ZIPCD" record "$DL/meta/record.json" "$TOTAL" "$MD5"

# --- range helper -------------------------------------------------------------
range_get() {
  local start="$1" end="$2" out="$3" attempt len
  len=$((end - start + 1))
  for attempt in $(seq 1 "$MAX_ATTEMPTS"); do
    rm -f "$out.part" "$out.headers"
    if curl --fail --silent --show-error --location --user-agent "$UA" \
        --retry 5 --retry-delay 5 --retry-all-errors \
        --speed-limit 1024 --speed-time 120 \
        --range "$start-$end" --dump-header "$out.headers" --output "$out.part" "$URL" \
      && [ "$(stat -c %s "$out.part")" = "$len" ] \
      && python3 -I "$ZIPCD" headers "$out.headers" "$start" "$end" "$TOTAL" "$ETAG" "$LAST_MODIFIED"; then
      mv "$out.part" "$out"
      rm -f "$out.headers"
      return 0
    fi
    echo "retry range $start-$end attempt=$attempt"
    sleep $((attempt * 5))
  done
  echo "FATAL: range $start-$end failed after $MAX_ATTEMPTS attempts" >&2
  return 1
}

# --- 2. central directory -----------------------------------------------------
range_get "$CD_START" "$((TOTAL - 1))" "$DL/meta/central_directory.bin"
python3 -I "$ZIPCD" tail "$DL/meta/central_directory.bin" "$TOTAL" "$SELECTION"

# --- 3. members ---------------------------------------------------------------
declare -i n_done=0 n_total=0
while IFS=$'\t' read -r -u 3 group cse station member rstart rend csize usize crc rows cols order; do
  [ "$group" = group ] && continue
  n_total+=1
  stem="${group}__${cse}__stn${station}"
  mat="$DL/mat/$stem.mat"
  if [ -s "$mat" ] && python3 -I "$ZIPCD" checkmat "$mat" "$SELECTION" "$member" 2>/dev/null; then
    echo "cache_hit $stem"
    n_done+=1
    continue
  fi
  rm -f "$mat"
  echo "--- $stem range=$rstart-$rend csize=$csize usize=$usize vdat=${rows}x${cols}"
  range_get "$rstart" "$rend" "$DL/tmp/$stem.zipmember"
  if ! python3 -I "$ZIPCD" member "$DL/tmp/$stem.zipmember" "$SELECTION" "$member" "$mat"; then
    rm -f "$DL/tmp/$stem.zipmember" "$mat"
    echo "FATAL: member $member failed validation" >&2
    exit 1
  fi
  rm -f "$DL/tmp/$stem.zipmember"
  n_done+=1
done 3< "$SELECTION"

if [ "$n_total" -ne 39 ] || [ "$n_done" -ne 39 ]; then
  echo "FATAL: completed $n_done of $n_total members (expected 39)" >&2
  exit 1
fi
rmdir "$DL/tmp" 2>/dev/null || true
du -sb "$DL" | awk '{print "download_bytes=" $1}'
echo "[$(date -Is)] download done dataset=$DATASET_ID members=$n_done"
