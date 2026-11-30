#!/usr/bin/env bash
# Download the 40 pinned RBSP-A EMFISIS WFR L2 spectral-matrix-diagonal daily
# CDFs (v1.6.4, 2016-04..2019-09, 692,428,979 bytes) from NASA GSFC's public
# HelioCloud bucket (SPDF CDAWeb mirror), plus the license evidence. Each file
# must match its pinned size and S3 ETag (MD5, or multipart MD5 over 8 MiB
# parts) and pass a semantic CDF check before it is kept.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="spdf_rbspa_emfisis_wfr_bfield_psd_f32"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
BUCKET="https://gov-nasa-hdrl-data1.s3.amazonaws.com/"
LICENSE_URL="https://science.data.nasa.gov/about/license"
DATACITE_URL="https://api.datacite.org/dois/10.48322/be1v-n754"
USER_AGENT="openzl-public-datasets-rbsp-emfisis/1.0"

mkdir -p "$DOWNLOAD_DIR/license" "$DOWNLOAD_DIR/days" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

export PYTHONDONTWRITEBYTECODE=1
TOOL=(python3 -I "$RECIPE_DIR/scripts/emfisis.py")
die() { echo "ERROR: $*" >&2; exit 1; }

python3 -I "$RECIPE_DIR/scripts/selftest.py"
[ "$(sha256sum "$RECIPE_DIR/sources.tsv" | cut -d' ' -f1)" = "dd9b05fdde50d9730163e6c0ba5752e7724b195e4b2bb9f56baf54e09c941a01" ] \
  || die "sources.tsv does not match the pinned SHA-256"

# 1. License evidence: NASA Science Data license page (CC0 for NASA-led
#    missions) and the DataCite record of the parent product DOI (cc0-1.0).
curl --fail --silent --show-error --location --retry 5 --retry-delay 3 --max-time 300 \
  --max-filesize 5000000 --user-agent "$USER_AGENT" \
  --output "$DOWNLOAD_DIR/license/nasa_science_data_license.html.part" "$LICENSE_URL" < /dev/null
mv "$DOWNLOAD_DIR/license/nasa_science_data_license.html.part" "$DOWNLOAD_DIR/license/nasa_science_data_license.html"
"${TOOL[@]}" check-license "$DOWNLOAD_DIR/license/nasa_science_data_license.html"
curl --fail --silent --show-error --location --retry 5 --retry-delay 3 --max-time 120 \
  --max-filesize 2000000 --user-agent "$USER_AGENT" \
  --output "$DOWNLOAD_DIR/license/datacite_10.48322_be1v-n754.json.part" "$DATACITE_URL" < /dev/null
mv "$DOWNLOAD_DIR/license/datacite_10.48322_be1v-n754.json.part" "$DOWNLOAD_DIR/license/datacite_10.48322_be1v-n754.json"
"${TOOL[@]}" check-datacite "$DOWNLOAD_DIR/license/datacite_10.48322_be1v-n754.json"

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
    echo "[$n/40] $date cached"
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
  "${TOOL[@]}" validate --file "$part" --date "$date" || { rm -f "$part"; die "$date: semantic CDF check failed"; }
  mv "$part" "$out"
  echo "$etag" > "$ok"
  echo "[$n/40] $date ok ($size bytes, version $version)"
done < "$RECIPE_DIR/sources.tsv"
[ "$n" = 40 ] || die "sources.tsv listed $n days, expected 40"

echo "[$(date -Is)] download done dataset=$DATASET_ID bytes=$(du -sb "$DOWNLOAD_DIR" | cut -f1)"
