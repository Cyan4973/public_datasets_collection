#!/usr/bin/env bash
# Download the 54 pinned MMS1 FPI DES fast-survey L2 distribution CDF files
# (v3.4.0, one burst-free fast-survey segment each, 6 per year over
# 2015-2017 and 2019-2024) from the NASA HelioCloud public S3 bucket, plus the
# license evidence. Every file must match its pinned size and S3 ETag, carry a
# valid CDF MD5 trailer, and pass identity/schema checks before it is kept.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="spdf_mms1_fpi_des_fast_dist_f32"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
BUCKET="https://gov-nasa-hdrl-data1.s3.amazonaws.com/"
LICENSE_URL="https://science.data.nasa.gov/about/license"
DATACITE_URL="https://api.datacite.org/dois/10.48322/cygs-gx59"
SOURCES_SHA256="b646a1d8a819ee8540c1fa6c437c5f2f02b57cad3dc9abf0a846f7657b23f722"
USER_AGENT="openzl-public-datasets-mms1-fpi/1.0"

mkdir -p "$DOWNLOAD_DIR/license" "$DOWNLOAD_DIR/cdf" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

export PYTHONDONTWRITEBYTECODE=1
TOOL=(python3 -I "$RECIPE_DIR/scripts/mms.py")
die() { echo "ERROR: $*" >&2; exit 1; }

[ "$(sha256sum "$RECIPE_DIR/sources.tsv" | cut -d' ' -f1)" = "$SOURCES_SHA256" ] \
  || die "sources.tsv does not match its pinned SHA-256"
python3 -I "$RECIPE_DIR/scripts/selftest.py"

# 1. License evidence: NASA Science Data license page (CC0 for NASA-led
#    missions) and the DataCite record of this exact product (cc0-1.0).
curl --fail --silent --show-error --location --retry 5 --retry-delay 3 --max-time 300 \
  --max-filesize 5000000 --user-agent "$USER_AGENT" \
  --output "$DOWNLOAD_DIR/license/nasa_science_data_license.html" "$LICENSE_URL" < /dev/null
curl --fail --silent --show-error --location --retry 5 --retry-delay 3 --max-time 300 \
  --max-filesize 5000000 --user-agent "$USER_AGENT" \
  --output "$DOWNLOAD_DIR/license/datacite_10.48322_cygs-gx59.json" "$DATACITE_URL" < /dev/null
"${TOOL[@]}" check-license "$DOWNLOAD_DIR/license/nasa_science_data_license.html" \
  "$DOWNLOAD_DIR/license/datacite_10.48322_cygs-gx59.json"

# 2. Liveness: one-byte range GET of the first pinned object.
first_key="$(sed -n 2p "$RECIPE_DIR/sources.tsv" | cut -f3)"
code="$(curl --silent --location --output /dev/null --write-out '%{http_code}' --range 0-0 \
  --max-time 60 --retry 3 --user-agent "$USER_AGENT" "$BUCKET$first_key" < /dev/null || true)"
[ "$code" = "206" ] || die "liveness check of $BUCKET$first_key returned HTTP $code"

# 3. Pinned CDF files: resumable, size + ETag + MD5 trailer + schema checked.
n=0
while IFS=$'\t' read -r segment year key size etag _lm dist_records; do
  [ "$segment" = "segment" ] && continue
  n=$((n + 1))
  out="$DOWNLOAD_DIR/cdf/$year/$(basename "$key")"
  mkdir -p "$(dirname "$out")"
  if [ -f "$out" ] && [ "$(stat -c %s "$out")" = "$size" ]; then
    echo "[$n] have $(basename "$out")"
    continue
  fi
  rm -f "$out"
  part="$out.part"
  if [ -f "$part" ] && [ "$(stat -c %s "$part")" -gt "$size" ]; then rm -f "$part"; fi
  if [ ! -f "$part" ] || [ "$(stat -c %s "$part")" -lt "$size" ]; then
    curl --fail --silent --show-error --location --continue-at - \
      --retry 10 --retry-delay 5 --retry-all-errors \
      --connect-timeout 60 --speed-limit 1024 --speed-time 120 \
      --user-agent "$USER_AGENT" --output "$part" "$BUCKET$key" < /dev/null
  fi
  [ "$(stat -c %s "$part")" = "$size" ] || { rm -f "$part"; die "$key: size mismatch"; }
  "${TOOL[@]}" etag-check "$part" "$etag" < /dev/null || { rm -f "$part"; die "$key: ETag mismatch"; }
  "${TOOL[@]}" validate "$part" "$segment" "$dist_records" < /dev/null || { rm -f "$part"; die "$key: invalid CDF"; }
  mv "$part" "$out"
  echo "[$n] got $(basename "$out") ($size bytes)"
done < "$RECIPE_DIR/sources.tsv"

# 4. Re-validate everything present (also covers files kept from earlier runs).
while IFS=$'\t' read -r segment year key size etag _lm dist_records; do
  [ "$segment" = "segment" ] && continue
  out="$DOWNLOAD_DIR/cdf/$year/$(basename "$key")"
  "${TOOL[@]}" etag-check "$out" "$etag" < /dev/null
  "${TOOL[@]}" validate "$out" "$segment" "$dist_records" < /dev/null
done < "$RECIPE_DIR/sources.tsv"

echo "[$(date -Is)] download done dataset=$DATASET_ID files=$n bytes=$(du -sb "$DOWNLOAD_DIR" | cut -f1)"
