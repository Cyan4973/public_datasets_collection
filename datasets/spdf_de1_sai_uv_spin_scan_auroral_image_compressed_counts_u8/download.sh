#!/usr/bin/env bash
# Download only the needed byte ranges of the 400 pinned DE-1 SAI UV daily CDFs
# from NASA's anonymous HelioCloud S3 mirror of SPDF/CDAWeb, plus the license
# evidence, and validate every payload.
#
# Each daily CDF is 2-25 MB, but ~90% of it is per-pixel float geolocation;
# the Image_Counts variable is one gzip CVVR of ~0.2-1 MB near the start of the
# file. scripts/sai.py plans, round by round, which 16 KiB blocks are still
# needed to walk CDR -> GDR -> zVDR/ADR chains -> VXR trees -> CVVR leaves of
# Image_Counts, Filter, Epoch and ExpandedCount; this script fetches those runs
# with curl byte-range GETs that carry If-Match on the pinned S3 ETag (an
# object changed since pinning answers 412 and aborts the run). Content-Range
# must name the pinned object size and the exact requested span. Finally every
# file is fully decoded and checked (identity attributes, no restrictive
# notice, layout, pinned ExpandedCount table, frame policy).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="spdf_de1_sai_uv_spin_scan_auroral_image_compressed_counts_u8"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
BUCKET="https://gov-nasa-hdrl-data1.s3.amazonaws.com/"
NASA_LICENSE_URL="https://science.data.nasa.gov/about/license"
USER_AGENT="openzl-public-datasets-de1-sai/1.0"
MAX_ROUNDS=12

mkdir -p "$DOWNLOAD_DIR/license" "$DOWNLOAD_DIR/ranges" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

export PYTHONDONTWRITEBYTECODE=1
TOOL=(python3 -I "$RECIPE_DIR/scripts/sai.py")
die() { echo "ERROR: $*" >&2; exit 1; }

python3 -I "$RECIPE_DIR/scripts/selftest.py"

# 1. License evidence: NASA Science Data license page (CC0 for NASA-led missions).
curl --fail --silent --show-error --location --retry 5 --retry-delay 3 \
  --max-time 300 --max-filesize 20000000 --user-agent "$USER_AGENT" \
  --output "$DOWNLOAD_DIR/license/nasa_science_data_license.html.part" "$NASA_LICENSE_URL" < /dev/null
mv "$DOWNLOAD_DIR/license/nasa_science_data_license.html.part" "$DOWNLOAD_DIR/license/nasa_science_data_license.html"
"${TOOL[@]}" check-license "$DOWNLOAD_DIR/license/nasa_science_data_license.html"

# 2. Liveness: one-byte range GET of the first pinned object.
first_key="$(sed -n 2p "$RECIPE_DIR/sources.tsv" | cut -f2)"
code="$(curl --silent --location --output /dev/null --write-out '%{http_code}' --range 0-0 \
  --max-time 60 --retry 3 --user-agent "$USER_AGENT" "$BUCKET$first_key" < /dev/null || true)"
[ "$code" = "206" ] || die "liveness check of $BUCKET$first_key returned HTTP $code"

# 3. Round-based range fetching until the planner reports nothing missing.
fetch_run() {  # stem first count lo hi size etag key
  local stem="$1" first="$2" count="$3" lo="$4" hi="$5" size="$6" etag="$7" key="$8"
  local dir="$DOWNLOAD_DIR/ranges/$stem"
  local out="$dir/${first}_${count}.bin" part="$dir/${first}_${count}.part" hdr="$dir/${first}_${count}.hdr"
  mkdir -p "$dir"
  rm -f "$part" "$hdr"
  local http
  http="$(curl --silent --show-error --location --range "$lo-$hi" \
    --header "If-Match: \"$etag\"" --retry 10 --retry-delay 5 --retry-all-errors \
    --connect-timeout 60 --speed-limit 1024 --speed-time 120 \
    --user-agent "$USER_AGENT" --dump-header "$hdr" --output "$part" \
    --write-out '%{http_code}' "$BUCKET$key" < /dev/null)" || die "$key: curl failed for $lo-$hi"
  [ "$http" = "206" ] || die "$key: HTTP $http for range $lo-$hi (412 = object changed since pinning)"
  local cr
  cr="$(tr -d '\r' < "$hdr" | awk 'tolower($1)=="content-range:"{print $2" "$3}' | tail -1)"
  [ "$cr" = "bytes $lo-$hi/$size" ] || die "$key: Content-Range '$cr' != 'bytes $lo-$hi/$size'"
  [ "$(stat -c %s "$part")" = "$((hi - lo + 1))" ] || die "$key: got $(stat -c %s "$part") bytes for $lo-$hi"
  mv "$part" "$out"
  rm -f "$hdr"
}

round=0
while :; do
  round=$((round + 1))
  [ "$round" -le "$MAX_ROUNDS" ] || die "ranges still missing after $MAX_ROUNDS rounds"
  plan="$("${TOOL[@]}" plan --downloads "$DOWNLOAD_DIR" --recipe-dir "$RECIPE_DIR")"
  if [ -z "$plan" ]; then
    echo "[$(date -Is)] round $round: nothing missing"
    break
  fi
  nruns="$(printf '%s\n' "$plan" | wc -l)"
  nbytes="$(printf '%s\n' "$plan" | awk '{s += $5 - $4 + 1} END {print s}')"
  echo "[$(date -Is)] round $round: fetching $nruns ranges, $nbytes bytes"
  while read -r stem first count lo hi size etag key; do
    fetch_run "$stem" "$first" "$count" "$lo" "$hi" "$size" "$etag" "$key"
  done <<< "$plan"
done

# 4. Semantic validation: identity attributes, no restrictive notice,
#    Image_Counts CDF_UINT1 [121,150] FILLVAL 255, pinned ExpandedCount,
#    Filter/Epoch per record, full decode with the frame policy.
"${TOOL[@]}" inventory --downloads "$DOWNLOAD_DIR" --recipe-dir "$RECIPE_DIR"

echo "[$(date -Is)] download done dataset=$DATASET_ID bytes=$(du -sb "$DOWNLOAD_DIR" | cut -f1)"
