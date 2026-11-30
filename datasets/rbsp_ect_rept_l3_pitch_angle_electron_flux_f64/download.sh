#!/usr/bin/env bash
# Range-fetch only the CDF records needed to decode FEDU (plus its identity
# attributes and energy / pitch-angle support grids) from 50 pinned RBSP-A
# ECT/REPT L3 'sectors' rel03 daily CDFs in the NASA HelioCloud public bucket,
# and one complete control file for a whole-file cross-check.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="rbsp_ect_rept_l3_pitch_angle_electron_flux_f64"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
LICENSE_URL="https://science.data.nasa.gov/about/license"
BUCKET="https://gov-nasa-hdrl-data1.s3.amazonaws.com/"
USER_AGENT="openzl-public-datasets-rbsp-rept/1.0"
CONTROL_DATE="20140726"
MAX_ROUNDS=200
PARALLEL=8

mkdir -p "$DOWNLOAD_DIR/license" "$DOWNLOAD_DIR/control" "$DOWNLOAD_DIR/days" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

export PYTHONDONTWRITEBYTECODE=1
TOOL=(python3 -I "$RECIPE_DIR/scripts/rept.py")
FETCH_RANGE="$RECIPE_DIR/scripts/fetch_range.sh"
die() { echo "ERROR: $*" >&2; exit 1; }

python3 -I "$RECIPE_DIR/scripts/selftest.py"

# 1. License evidence: NASA Science Data license page (CC0 for NASA-led missions).
curl --fail --silent --show-error --location --retry 5 --retry-delay 3 \
  --max-time 300 --max-filesize 5000000 --user-agent "$USER_AGENT" \
  --output "$DOWNLOAD_DIR/license/nasa_science_data_license.html.part" "$LICENSE_URL" < /dev/null
mv "$DOWNLOAD_DIR/license/nasa_science_data_license.html.part" "$DOWNLOAD_DIR/license/nasa_science_data_license.html"
"${TOOL[@]}" check-license "$DOWNLOAD_DIR/license/nasa_science_data_license.html"

# 2. Liveness: one-byte range GET of the first pinned object.
first_key="$(sed -n 2p "$RECIPE_DIR/sources.tsv" | cut -f3)"
code="$(curl --silent --location --output /dev/null --write-out '%{http_code}' --range 0-0 \
  --max-time 60 --retry 3 --user-agent "$USER_AGENT" "$BUCKET$first_key" < /dev/null || true)"
[ "$code" = "206" ] || die "liveness check of $BUCKET$first_key returned HTTP $code"

# 3. CDF records over 16 KiB blocks: each round, every unresolved day reports
#    all blocks its parser needs next (CDR/GDR, zVDR chain, attribute chain,
#    support-variable VVRs, the FEDU VXR tree level by level, finally all FEDU
#    CVVRs); contiguous blocks are coalesced into one ranged GET.
complete=0
for round in $(seq 1 "$MAX_ROUNDS"); do
  set +e
  "${TOOL[@]}" plan --downloads "$DOWNLOAD_DIR" --recipe-dir "$RECIPE_DIR"
  status=$?
  set -e
  if [ "$status" = 0 ]; then
    complete=1
    break
  fi
  [ "$status" = 3 ] || exit "$status"
  echo "round=$round runs=$(wc -l < "$DOWNLOAD_DIR/block_requests.tsv")"
  tr '\t' '\n' < "$DOWNLOAD_DIR/block_requests.tsv" \
    | xargs -d '\n' -n 6 -P "$PARALLEL" bash "$FETCH_RANGE"
done
[ "$complete" = 1 ] || die "CDF block plan did not converge within $MAX_ROUNDS rounds"

# 4. Control: the complete file of the pinned control day (resumable); its MD5
#    must equal the pinned single-part S3 ETag.
control_line="$(awk -F'\t' -v d="$CONTROL_DATE" '$1 == d' "$RECIPE_DIR/sources.tsv")"
[ -n "$control_line" ] || die "control day missing from sources.tsv"
control_key="$(echo "$control_line" | cut -f3)"
control_size="$(echo "$control_line" | cut -f4)"
control_etag="$(echo "$control_line" | cut -f5)"
control_out="$DOWNLOAD_DIR/control/$(basename "$control_key")"
if [ ! -f "$control_out" ] || [ "$(stat -c %s "$control_out")" != "$control_size" ]; then
  part="$control_out.part"
  if [ -f "$part" ] && [ "$(stat -c %s "$part")" -gt "$control_size" ]; then rm -f "$part"; fi
  if [ ! -f "$part" ] || [ "$(stat -c %s "$part")" -lt "$control_size" ]; then
    curl --fail --silent --show-error --location --continue-at - \
      --retry 10 --retry-delay 5 --retry-all-errors \
      --connect-timeout 60 --speed-limit 1024 --speed-time 120 \
      --user-agent "$USER_AGENT" --output "$part" "$BUCKET$control_key" < /dev/null
  fi
  [ "$(stat -c %s "$part")" = "$control_size" ] || { rm -f "$part"; die "control file size mismatch"; }
  [ "$(md5sum "$part" | cut -d' ' -f1)" = "$control_etag" ] || { rm -f "$part"; die "control file MD5 != pinned ETag"; }
  [ "$(head -c 8 "$part" | od -An -tx1 | tr -d ' \n')" = "cdf300010000ffff" ] || { rm -f "$part"; die "control file is not an uncompressed CDF v3"; }
  mv "$part" "$control_out"
fi

# 5. Semantic validation: identity attributes, FEDU CDF_DOUBLE [17,12] GZIP,
#    energy and pitch grids, every CVVR inflated, value checks, and the control
#    day's range decode equal to its whole-file decode.
"${TOOL[@]}" inventory --downloads "$DOWNLOAD_DIR" --recipe-dir "$RECIPE_DIR"

echo "[$(date -Is)] download done dataset=$DATASET_ID bytes=$(du -sb "$DOWNLOAD_DIR" | cut -f1)"
