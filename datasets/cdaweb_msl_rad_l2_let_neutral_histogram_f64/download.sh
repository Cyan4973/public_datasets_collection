#!/usr/bin/env bash
# Download the 1,236 pinned MSL RAD Level-2 observation daily CDFs
# (msl_rad_obs-l2_YYYYDDD_vNN.cdf, latest vNN per day, every third available
# day 2015-274..2025-365; 156,482,390 bytes) from NASA GSFC's public
# HelioCloud bucket (SPDF CDAWeb mirror), plus the license evidence. Each file
# must match its pinned size and S3 ETag (single-part MD5) and pass a semantic
# CDF check before it is kept.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="cdaweb_msl_rad_l2_let_neutral_histogram_f64"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
BUCKET="https://gov-nasa-hdrl-data1.s3.amazonaws.com/"
LICENSE_URL="https://science.data.nasa.gov/about/license"
DATACITE_URL="https://api.datacite.org/dois/10.48322/20qb-4e17"
USER_AGENT="openzl-public-datasets-msl-rad/1.0"
N_FILES=1236

mkdir -p "$DOWNLOAD_DIR/license" "$DOWNLOAD_DIR/days" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

export PYTHONDONTWRITEBYTECODE=1
TOOL=(python3 -I "$RECIPE_DIR/scripts/msl_rad.py")
die() { echo "ERROR: $*" >&2; exit 1; }

python3 -I "$RECIPE_DIR/scripts/selftest.py"
[ "$(sha256sum "$RECIPE_DIR/sources.tsv" | cut -d' ' -f1)" = "28fbd551c3d24a5883b2351e25a9477e6ec33b2ba426efd87ffd4445f40a6664" ] \
  || die "sources.tsv does not match the pinned SHA-256"

# 1. License evidence: NASA Science Data license page (CC0 for NASA-led
#    missions) and the DataCite record of this exact product DOI (cc0-1.0).
curl --fail --silent --show-error --location --retry 5 --retry-delay 3 --max-time 300 \
  --max-filesize 5000000 --user-agent "$USER_AGENT" \
  --output "$DOWNLOAD_DIR/license/nasa_science_data_license.html.part" "$LICENSE_URL" < /dev/null
mv "$DOWNLOAD_DIR/license/nasa_science_data_license.html.part" "$DOWNLOAD_DIR/license/nasa_science_data_license.html"
"${TOOL[@]}" check-license "$DOWNLOAD_DIR/license/nasa_science_data_license.html"
curl --fail --silent --show-error --location --retry 5 --retry-delay 3 --max-time 120 \
  --max-filesize 2000000 --user-agent "$USER_AGENT" \
  --output "$DOWNLOAD_DIR/license/datacite_10.48322_20qb-4e17.json.part" "$DATACITE_URL" < /dev/null
mv "$DOWNLOAD_DIR/license/datacite_10.48322_20qb-4e17.json.part" "$DOWNLOAD_DIR/license/datacite_10.48322_20qb-4e17.json"
"${TOOL[@]}" check-datacite "$DOWNLOAD_DIR/license/datacite_10.48322_20qb-4e17.json"

# 2. Liveness: one-byte range GET of the first pinned object.
first_key="$(sed -n 2p "$RECIPE_DIR/sources.tsv" | cut -f3)"
code="$(curl --silent --location --output /dev/null --write-out '%{http_code}' --range 0-0 \
  --max-time 60 --retry 3 --user-agent "$USER_AGENT" "$BUCKET$first_key" < /dev/null || true)"
[ "$code" = "206" ] || die "liveness check of $BUCKET$first_key returned HTTP $code"

# 3. Daily files (~127 KB each; resumable; .part until size + MD5 + semantic check pass).
n=0
while IFS=$'\t' read -r day version key size etag _lm; do
  [ "$day" = "day" ] && continue
  n=$((n + 1))
  out="$DOWNLOAD_DIR/days/$(basename "$key")"
  ok="$out.ok"
  if [ -f "$out" ] && [ -f "$ok" ] && [ "$(stat -c %s "$out")" = "$size" ] && [ "$(cat "$ok")" = "$etag" ]; then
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
  [ "$(stat -c %s "$part")" = "$size" ] || { rm -f "$part"; die "$day: size mismatch (want $size)"; }
  "${TOOL[@]}" md5 "$part" "$etag" || { rm -f "$part"; die "$day: content does not match S3 ETag $etag"; }
  "${TOOL[@]}" validate --file "$part" --day "$day" --version "$version" > /dev/null \
    || { rm -f "$part"; die "$day: semantic CDF check failed"; }
  mv "$part" "$out"
  echo "$etag" > "$ok"
  if [ $((n % 50)) -eq 0 ]; then echo "[$(date -Is)] [$n/$N_FILES] through $day ok"; fi
done < "$RECIPE_DIR/sources.tsv"
[ "$n" = "$N_FILES" ] || die "sources.tsv listed $n days, expected $N_FILES"
count="$(find "$DOWNLOAD_DIR/days" -name '*.cdf' -type f | wc -l)"
[ "$count" = "$N_FILES" ] || die "$count CDF files present, expected $N_FILES"

echo "[$(date -Is)] download done dataset=$DATASET_ID files=$count bytes=$(du -sb "$DOWNLOAD_DIR" | cut -f1)"
