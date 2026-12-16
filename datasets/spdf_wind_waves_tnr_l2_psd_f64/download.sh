#!/usr/bin/env bash
# Download the 33 pinned Wind/WAVES TNR Level-2 daily CDFs (wi_l2_wav_tnr,
# 1995-2025, 211,662,755 bytes) from NASA GSFC's public HelioCloud bucket
# (SPDF CDAWeb mirror), plus the license evidence. Each file must match its
# pinned size and single-part S3 ETag (MD5) and pass a structural / identity
# CDF check (PSD_V2 CDF_DOUBLE [96] fully inflated, pinned frequency grid)
# before it is kept.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="spdf_wind_waves_tnr_l2_psd_f64"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
BUCKET="https://gov-nasa-hdrl-data1.s3.amazonaws.com/"
LICENSE_URL="https://science.data.nasa.gov/about/license"
USER_AGENT="openzl-public-datasets-wind-tnr/1.0"
SOURCES_SHA256="351aa2b1f907ff1cf32f6ee5160981e59695450002fae8fe135e71daefcf2470"
N_DAYS=33

mkdir -p "$DOWNLOAD_DIR/license" "$DOWNLOAD_DIR/days" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

export PYTHONDONTWRITEBYTECODE=1
TOOL=(python3 -I "$RECIPE_DIR/scripts/tnr.py")
die() { echo "ERROR: $*" >&2; exit 1; }

python3 -I "$RECIPE_DIR/scripts/selftest.py"
[ "$(sha256sum "$RECIPE_DIR/sources.tsv" | cut -d' ' -f1)" = "$SOURCES_SHA256" ] \
  || die "sources.tsv does not match the pinned SHA-256"

# 1. License evidence: NASA Science Data license page (CC0 for NASA-led missions).
curl --fail --silent --show-error --location --retry 5 --retry-delay 3 --max-time 300 \
  --max-filesize 5000000 --user-agent "$USER_AGENT" \
  --output "$DOWNLOAD_DIR/license/nasa_science_data_license.html.part" "$LICENSE_URL" < /dev/null
mv "$DOWNLOAD_DIR/license/nasa_science_data_license.html.part" "$DOWNLOAD_DIR/license/nasa_science_data_license.html"
"${TOOL[@]}" check-license "$DOWNLOAD_DIR/license/nasa_science_data_license.html"

# 2. Liveness: one-byte range GET of the first pinned object.
first_key="$(sed -n 2p "$RECIPE_DIR/sources.tsv" | cut -f3)"
code="$(curl --silent --location --output /dev/null --write-out '%{http_code}' --range 0-0 \
  --max-time 60 --retry 3 --user-agent "$USER_AGENT" "$BUCKET$first_key" < /dev/null || true)"
[ "$code" = "206" ] || die "liveness check of $BUCKET$first_key returned HTTP $code"

# 3. Daily files (resumable; .part until size + ETag + semantic check pass).
n=0
while IFS=$'\t' read -r date version key size etag _lm; do
  [ "$date" = "date" ] && continue
  n=$((n + 1))
  out="$DOWNLOAD_DIR/days/$(basename "$key")"
  ok="$out.ok"
  if [ -f "$out" ] && [ -f "$ok" ] && [ "$(stat -c %s "$out")" = "$size" ] && [ "$(cat "$ok")" = "$etag" ]; then
    echo "[$n/$N_DAYS] $date cached"
    continue
  fi
  rm -f "$ok"
  part="$out.part"
  [ -f "$out" ] && mv "$out" "$part"
  if [ -f "$part" ] && [ "$(stat -c %s "$part")" -gt "$size" ]; then rm -f "$part"; fi
  if [ ! -f "$part" ] || [ "$(stat -c %s "$part")" -lt "$size" ]; then
    curl --fail --silent --show-error --location --continue-at - \
      --retry 10 --retry-delay 5 --retry-all-errors \
      --connect-timeout 60 --speed-limit 1024 --speed-time 120 \
      --user-agent "$USER_AGENT" --output "$part" "$BUCKET$key" < /dev/null
  fi
  [ "$(stat -c %s "$part")" = "$size" ] || { rm -f "$part"; die "$date: size mismatch (want $size)"; }
  "${TOOL[@]}" etag "$part" "$etag" || { rm -f "$part"; die "$date: content does not match S3 ETag $etag"; }
  "${TOOL[@]}" validate --file "$part" --date "$date" --version "$version" \
    || { rm -f "$part"; die "$date: semantic CDF check failed"; }
  mv "$part" "$out"
  echo "$etag" > "$ok"
  echo "[$n/$N_DAYS] $date ok ($size bytes, version $version)"
done < "$RECIPE_DIR/sources.tsv"
[ "$n" = "$N_DAYS" ] || die "sources.tsv listed $n days, expected $N_DAYS"

echo "[$(date -Is)] download done dataset=$DATASET_ID bytes=$(du -sb "$DOWNLOAD_DIR" | cut -f1)"
