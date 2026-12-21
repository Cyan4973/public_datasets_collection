#!/usr/bin/env bash
# Download the 12 pinned Polar VIS Earth Camera daily CDFs (one per year,
# YYYY-06-01, 1996-2007) whole from NASA's anonymous HelioCloud S3 mirror of
# SPDF/CDAWeb, plus the license evidence, and validate every payload (size,
# MD5 = S3 ETag, CDF v3 magic, identity attributes and a full decode of
# Image_Counts with the frame policy).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="spdf_polar_vis_earth_camera_compressed_counts_u8"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
BUCKET="https://gov-nasa-hdrl-data1.s3.amazonaws.com/"
DATACITE_E0="https://api.datacite.org/dois/10.48322/ma2e-tm75"
DATACITE_KP="https://api.datacite.org/dois/10.48322/acg3-wk97"
NASA_LICENSE_URL="https://science.data.nasa.gov/about/license"
USER_AGENT="openzl-public-datasets-polar-vis/1.0"
EXPECTED_FILES=12

mkdir -p "$DOWNLOAD_DIR/license" "$DOWNLOAD_DIR/cdf" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

export PYTHONDONTWRITEBYTECODE=1
TOOL=(python3 -I "$RECIPE_DIR/scripts/polar_vis.py")
die() { echo "ERROR: $*" >&2; exit 1; }

python3 -I "$RECIPE_DIR/scripts/selftest.py"

# 1. License evidence: DataCite records of the two Polar VIS Earth Camera DOIs
#    (CC0-1.0) and the NASA Science Data license page (CC0 for NASA-led missions).
fetch_small() {
  curl --fail --silent --show-error --location --retry 5 --retry-delay 3 \
    --max-time 300 --max-filesize 20000000 --user-agent "$USER_AGENT" \
    --output "$2.part" "$1" < /dev/null
  mv "$2.part" "$2"
}
fetch_small "$DATACITE_E0" "$DOWNLOAD_DIR/license/datacite_10.48322_ma2e-tm75.json"
fetch_small "$DATACITE_KP" "$DOWNLOAD_DIR/license/datacite_10.48322_acg3-wk97.json"
fetch_small "$NASA_LICENSE_URL" "$DOWNLOAD_DIR/license/nasa_science_data_license.html"
"${TOOL[@]}" check-license "$DOWNLOAD_DIR/license/datacite_10.48322_ma2e-tm75.json" \
  "$DOWNLOAD_DIR/license/datacite_10.48322_acg3-wk97.json" \
  "$DOWNLOAD_DIR/license/nasa_science_data_license.html"

# 2. Liveness: one-byte range GET of the first pinned object.
first_key="$(sed -n 2p "$RECIPE_DIR/sources.tsv" | cut -f3)"
code="$(curl --silent --location --output /dev/null --write-out '%{http_code}' --range 0-0 \
  --max-time 60 --retry 3 --user-agent "$USER_AGENT" "$BUCKET$first_key" < /dev/null || true)"
[ "$code" = "206" ] || die "liveness check of $BUCKET$first_key returned HTTP $code"

# 3. Whole files, resumable; size, MD5 (single-part S3 ETag) and CDF v3 magic
#    checked before the .part file is renamed.
n=0
while IFS=$'\t' read -r year date key size md5 _lm; do
  [ "$year" = "year" ] && continue
  n=$((n + 1))
  out="$DOWNLOAD_DIR/cdf/$(basename "$key")"
  if [ -f "$out" ] && [ "$(stat -c %s "$out")" = "$size" ]; then
    echo "[$n/$EXPECTED_FILES] have $(basename "$key")"
    continue
  fi
  part="$out.part"
  if [ -f "$part" ] && [ "$(stat -c %s "$part")" -gt "$size" ]; then rm -f "$part"; fi
  if [ ! -f "$part" ] || [ "$(stat -c %s "$part")" -lt "$size" ]; then
    curl --fail --silent --show-error --location --continue-at - \
      --retry 10 --retry-delay 5 --retry-all-errors \
      --connect-timeout 60 --speed-limit 1024 --speed-time 120 \
      --user-agent "$USER_AGENT" --output "$part" "$BUCKET$key" < /dev/null
  fi
  [ "$(stat -c %s "$part")" = "$size" ] || { rm -f "$part"; die "$key: size mismatch"; }
  got="$(md5sum "$part" | cut -d' ' -f1)"
  [ "$got" = "$md5" ] || { rm -f "$part"; die "$key: MD5 $got != pinned $md5"; }
  [ "$(head -c 8 "$part" | od -An -tx1 | tr -d ' \n')" = "cdf300010000ffff" ] \
    || { rm -f "$part"; die "$key: not an uncompressed CDF v3"; }
  mv "$part" "$out"
  echo "[$n/$EXPECTED_FILES] got $(basename "$key") ($size bytes, MD5 ok)"
done < "$RECIPE_DIR/sources.tsv"
[ "$n" = "$EXPECTED_FILES" ] || die "sources.tsv listed $n files, expected $EXPECTED_FILES"

# 4. Re-check MD5 of every kept file (also covers files from earlier runs).
while IFS=$'\t' read -r year date key size md5 _lm; do
  [ "$year" = "year" ] && continue
  got="$(md5sum "$DOWNLOAD_DIR/cdf/$(basename "$key")" | cut -d' ' -f1)"
  [ "$got" = "$md5" ] || die "$key: MD5 $got != pinned $md5 (delete the file and re-run)"
done < "$RECIPE_DIR/sources.tsv"

# 5. Semantic validation: identity attributes, Sensor 0, Image_Counts
#    CDF_UINT1 [256,256] FILLVAL 255, per-record variables, full decode.
"${TOOL[@]}" inventory --downloads "$DOWNLOAD_DIR" --recipe-dir "$RECIPE_DIR"

echo "[$(date -Is)] download done dataset=$DATASET_ID bytes=$(du -sb "$DOWNLOAD_DIR" | cut -f1)"
