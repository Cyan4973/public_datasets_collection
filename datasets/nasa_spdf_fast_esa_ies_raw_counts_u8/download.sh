#!/usr/bin/env bash
# Download the 80 pinned FAST ESA L2 ion-survey orbit CDFs (whole files) from
# NASA's anonymous HelioCloud S3 mirror of SPDF/CDAWeb, plus the license
# evidence, and validate every payload (size, S3 ETag = MD5, CDF identity and
# a full decode of the 'data' variable).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="nasa_spdf_fast_esa_ies_raw_counts_u8"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
BUCKET="https://gov-nasa-hdrl-data1.s3.amazonaws.com/"
DATACITE_URL="https://api.datacite.org/dois/10.48322/9t9w-1q28"
SPASE_URL="https://spase-metadata.org/NASA/NumericalData/FAST/ESA/L2/Ion/Survey/PT0.625S"
NASA_LICENSE_URL="https://science.data.nasa.gov/about/license"
USER_AGENT="openzl-public-datasets-fast-ies/1.0"
EXPECTED_FILES=80

mkdir -p "$DOWNLOAD_DIR/license" "$DOWNLOAD_DIR/cdf" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

export PYTHONDONTWRITEBYTECODE=1
TOOL=(python3 -I "$RECIPE_DIR/scripts/fast_ies.py")
die() { echo "ERROR: $*" >&2; exit 1; }

python3 -I "$RECIPE_DIR/scripts/selftest.py"

# 1. License evidence: DataCite DOI record (CC0-1.0), SPASE record (CC0-1.0),
#    NASA Science Data license page (CC0 for NASA-led missions).
fetch_small() {
  curl --fail --silent --show-error --location --retry 5 --retry-delay 3 \
    --max-time 300 --max-filesize 20000000 --user-agent "$USER_AGENT" \
    --output "$2.part" "$1" < /dev/null
  mv "$2.part" "$2"
}
fetch_small "$DATACITE_URL" "$DOWNLOAD_DIR/license/datacite_10.48322_9t9w-1q28.json"
fetch_small "$SPASE_URL" "$DOWNLOAD_DIR/license/spase_fast_esa_l2_ion_survey.html"
fetch_small "$NASA_LICENSE_URL" "$DOWNLOAD_DIR/license/nasa_science_data_license.html"
"${TOOL[@]}" check-license "$DOWNLOAD_DIR/license/datacite_10.48322_9t9w-1q28.json" \
  "$DOWNLOAD_DIR/license/spase_fast_esa_l2_ion_survey.html" \
  "$DOWNLOAD_DIR/license/nasa_science_data_license.html"

# 2. Liveness: one-byte range GET of the first pinned object.
first_key="$(sed -n 2p "$RECIPE_DIR/sources.tsv" | cut -f3)"
code="$(curl --silent --location --output /dev/null --write-out '%{http_code}' --range 0-0 \
  --max-time 60 --retry 3 --user-agent "$USER_AGENT" "$BUCKET$first_key" < /dev/null || true)"
[ "$code" = "206" ] || die "liveness check of $BUCKET$first_key returned HTTP $code"

# 3. Whole files, resumable; size, S3 ETag and CDF v3 magic checked before
#    the .part file is renamed.
n=0
while IFS=$'\t' read -r start orbit key size etag _lm; do
  [ "$start" = "start" ] && continue
  n=$((n + 1))
  out="$DOWNLOAD_DIR/cdf/$(basename "$key")"
  parts=0
  case "$etag" in *-*) parts="${etag##*-}" ;; esac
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
  got="$("${TOOL[@]}" s3-etag "$part" "$parts")"
  [ "$got" = "$etag" ] || { rm -f "$part"; die "$key: S3 ETag $got != pinned $etag"; }
  [ "$(head -c 8 "$part" | od -An -tx1 | tr -d ' \n')" = "cdf300010000ffff" ] \
    || { rm -f "$part"; die "$key: not an uncompressed CDF v3"; }
  mv "$part" "$out"
  echo "[$n/$EXPECTED_FILES] got $(basename "$key") ($size bytes, ETag ok)"
done < "$RECIPE_DIR/sources.tsv"
[ "$n" = "$EXPECTED_FILES" ] || die "sources.tsv listed $n files, expected $EXPECTED_FILES"

# 4. Re-check ETags of every kept file (also covers files from earlier runs).
while IFS=$'\t' read -r start orbit key size etag _lm; do
  [ "$start" = "start" ] && continue
  parts=0
  case "$etag" in *-*) parts="${etag##*-}" ;; esac
  got="$("${TOOL[@]}" s3-etag "$DOWNLOAD_DIR/cdf/$(basename "$key")" "$parts")"
  [ "$got" = "$etag" ] || die "$key: S3 ETag $got != pinned $etag (delete the file and re-run)"
done < "$RECIPE_DIR/sources.tsv"

# 5. Semantic validation: identity attributes, 'data' CDF_UINT1 [64,96] with
#    FILLVAL 255, data_quality overflow-bit definition, per-sweep mode
#    variables, full decode of every file.
"${TOOL[@]}" inventory --downloads "$DOWNLOAD_DIR" --recipe-dir "$RECIPE_DIR"

echo "[$(date -Is)] download done dataset=$DATASET_ID bytes=$(du -sb "$DOWNLOAD_DIR" | cut -f1)"
