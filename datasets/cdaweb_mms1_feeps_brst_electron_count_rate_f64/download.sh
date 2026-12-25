#!/usr/bin/env bash
# Download the 234 pinned MMS1 FEEPS burst L2 electron CDFs (v7.1.1, one per
# UTC day, 2015-09 .. 2016-04) from NASA SPDF/CDAWeb plus the license evidence.
# Every file is checked for size, MD5-based S3 ETag (from the HelioCloud
# mirror listing that pinned it), its internal CDF MD5 trailer, identity
# globals and the count_rate schema before it is accepted.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="cdaweb_mms1_feeps_brst_electron_count_rate_f64"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$DOWNLOAD_DIR/cdf" "$DOWNLOAD_DIR/license" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

die() { echo "ERROR: $*" >&2; exit 1; }
export PYTHONDONTWRITEBYTECODE=1
TOOL=(python3 -I "$RECIPE_DIR/scripts/feeps.py")
USER_AGENT="openzl-public-datasets-collection/1.0 (recipe $DATASET_ID)"
CDAWEB="https://cdaweb.gsfc.nasa.gov/pub/data/"
S3_PREFIX="spdf/cdaweb/data/"
SOURCES_SHA256="c97a18f79a7a648a7264b292e637029fccb101497774804e7dc0e094fee4438d"
LICENSE_URL="https://science.data.nasa.gov/about/license"
DATACITE_URL="https://api.datacite.org/dois/10.48322/9h93-nj07"

# 0. The pinned file list must be the committed one.
echo "$SOURCES_SHA256  $RECIPE_DIR/sources.tsv" | sha256sum -c - >/dev/null \
  || die "sources.tsv does not match its pinned SHA-256"
[ "$(($(wc -l < "$RECIPE_DIR/sources.tsv") - 1))" = "234" ] || die "sources.tsv must list 234 files"

# 1. License evidence (small documents).
curl --fail --silent --show-error --location --retry 5 --retry-delay 3 --max-time 300 \
  --max-filesize 5000000 --user-agent "$USER_AGENT" \
  --output "$DOWNLOAD_DIR/license/nasa_science_data_license.html" "$LICENSE_URL" < /dev/null
curl --fail --silent --show-error --location --retry 5 --retry-delay 3 --max-time 300 \
  --max-filesize 5000000 --user-agent "$USER_AGENT" \
  --output "$DOWNLOAD_DIR/license/datacite_10.48322_9h93-nj07.json" "$DATACITE_URL" < /dev/null
"${TOOL[@]}" check-license "$DOWNLOAD_DIR/license"

# 2. Liveness: one-byte range GET of the first pinned object.
first_key="$(sed -n 2p "$RECIPE_DIR/sources.tsv" | cut -f2)"
first_url="$CDAWEB${first_key#"$S3_PREFIX"}"
code="$(curl --silent --location --output /dev/null --write-out '%{http_code}' --range 0-0 \
  --max-time 60 --retry 3 --user-agent "$USER_AGENT" "$first_url" < /dev/null || true)"
[ "$code" = "206" ] || die "liveness check of $first_url returned HTTP $code"

# 3. Pinned CDF files: resumable; size + ETag + MD5 trailer + identity/schema checked.
n=0
while IFS=$'\t' read -r start key size etag; do
  [ "$start" = "start" ] && continue
  n=$((n + 1))
  name="$(basename "$key")"
  url="$CDAWEB${key#"$S3_PREFIX"}"
  out="$DOWNLOAD_DIR/cdf/$name"
  if [ -f "$out" ] && [ "$(stat -c %s "$out")" = "$size" ]; then
    echo "[$n] have $name"
    continue
  fi
  rm -f "$out"
  part="$out.part"
  if [ -f "$part" ] && [ "$(stat -c %s "$part")" -gt "$size" ]; then rm -f "$part"; fi
  if [ ! -f "$part" ] || [ "$(stat -c %s "$part")" -lt "$size" ]; then
    curl --fail --silent --show-error --location --continue-at - \
      --retry 10 --retry-delay 5 --retry-all-errors \
      --connect-timeout 60 --speed-limit 1024 --speed-time 120 \
      --user-agent "$USER_AGENT" --output "$part" "$url" < /dev/null
  fi
  [ "$(stat -c %s "$part")" = "$size" ] || { rm -f "$part"; die "$name: size mismatch"; }
  "${TOOL[@]}" s3-etag "$part" "$etag" < /dev/null || { rm -f "$part"; die "$name: ETag (MD5) mismatch"; }
  "${TOOL[@]}" validate "$part" "$start" < /dev/null || { rm -f "$part"; die "$name: invalid CDF"; }
  mv "$part" "$out"
  echo "[$n] got $name ($size bytes)"
done < "$RECIPE_DIR/sources.tsv"

# 4. Re-check everything present (also covers files kept from earlier runs).
while IFS=$'\t' read -r start key size etag; do
  [ "$start" = "start" ] && continue
  out="$DOWNLOAD_DIR/cdf/$(basename "$key")"
  [ "$(stat -c %s "$out")" = "$size" ] || die "$(basename "$out"): size mismatch on re-check"
  "${TOOL[@]}" s3-etag "$out" "$etag" < /dev/null || die "$(basename "$out"): ETag mismatch on re-check"
done < "$RECIPE_DIR/sources.tsv"

echo "[$(date -Is)] download done dataset=$DATASET_ID files=$n bytes=$(du -sb "$DOWNLOAD_DIR" | cut -f1)"
