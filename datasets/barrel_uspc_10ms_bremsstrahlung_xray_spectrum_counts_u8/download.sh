#!/usr/bin/env bash
# Download the 13 pinned BARREL campaign-4 Level-2 USPC (10 ms X-ray spectra)
# daily CDFs (payloads 4A-4H, August 2016; 336,915,026 bytes) from the NASA
# SPDF CDAWeb archive mirror in the public NASA HDRL S3 bucket
# (gov-nasa-hdrl-data1/spdf/cdaweb/data/barrel/l2/<payload>/uspc/, same files
# as https://cdaweb.gsfc.nasa.gov/sp_phys/data/barrel/l2/<payload>/uspc/),
# plus license evidence (8 DataCite DOI records, NASA Science Data license).
# Every file must match its pinned size and S3 ETag (MD5 / multipart MD5 over
# 8 MiB parts) and pass the structural CDF check + full Counts decode of
# scripts/barrel_uspc.py before it is kept; SHA-256s go to meta/sha256.tsv.
# The 3 campaign-4 files with > 4.5 M records (excluded.tsv) are not fetched.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="barrel_uspc_10ms_bremsstrahlung_xray_spectrum_counts_u8"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
BUCKET="https://gov-nasa-hdrl-data1.s3.amazonaws.com/"
NASA_LICENSE_URL="https://science.data.nasa.gov/about/license"
DOIS="qqaw-g498 x1vj-7e22 0exd-5863 te8x-0295 3azn-hd29 d1b9-1265 evdm-e082 np9h-zy23"
USER_AGENT="openzl-public-datasets-barrel-uspc/1.0"
SOURCES_SHA256="8d846a316f2c55d52077ee7e1f38a5e03ea77f20d2277a39faaa6aea2e127916"
N_FILES=13

mkdir -p "$DOWNLOAD_DIR/license" "$DOWNLOAD_DIR/meta" "$DOWNLOAD_DIR/cdf" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

export PYTHONDONTWRITEBYTECODE=1
TOOL=(python3 -I "$RECIPE_DIR/scripts/barrel_uspc.py")
die() { echo "ERROR: $*" >&2; exit 1; }

python3 -I "$RECIPE_DIR/scripts/selftest.py"
[ "$(sha256sum "$RECIPE_DIR/sources.tsv" | cut -d' ' -f1)" = "$SOURCES_SHA256" ] \
  || die "sources.tsv does not match the pinned SHA-256"

# 1. License evidence: DataCite record of each payload's USPC DOI (rightsList
#    CC0-1.0) and the NASA Science Data license page (CC0 for NASA-led missions).
fetch_small() {  # url out max_bytes
  curl --fail --silent --show-error --location --retry 5 --retry-delay 3 --max-time 300 \
    --max-filesize "$3" --user-agent "$USER_AGENT" --output "$2.part" "$1" < /dev/null
  mv "$2.part" "$2"
}
for d in $DOIS; do
  fetch_small "https://api.datacite.org/dois/10.48322/$d" "$DOWNLOAD_DIR/license/datacite_$d.json" 2000000
done
fetch_small "$NASA_LICENSE_URL" "$DOWNLOAD_DIR/license/nasa_science_data_license.html" 5000000
"${TOOL[@]}" check-license "$DOWNLOAD_DIR/license"

# 2. Liveness: one-byte range GET of the first pinned object.
first_key="$(sed -n 2p "$RECIPE_DIR/sources.tsv" | cut -f3)"
code="$(curl --silent --location --output /dev/null --write-out '%{http_code}' --range 0-0 \
  --max-time 60 --retry 3 --user-agent "$USER_AGENT" "$BUCKET$first_key" < /dev/null || true)"
[ "$code" = "206" ] || die "liveness check of $BUCKET$first_key returned HTTP $code"

# 3. Daily CDFs (5-52 MB each; resumable; .part until size + ETag + CDF check pass).
n=0
while IFS=$'\t' read -r payload date key size etag _lm records; do
  [ "$payload" = "payload" ] && continue
  n=$((n + 1))
  out="$DOWNLOAD_DIR/cdf/$(basename "$key")"
  ok="$out.ok"
  if [ -f "$out" ] && [ -f "$ok" ] && [ "$(stat -c %s "$out")" = "$size" ] && [ "$(cat "$ok")" = "$etag" ]; then
    echo "[$n/$N_FILES] have $(basename "$key")"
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
  [ "$(stat -c %s "$part")" = "$size" ] || { rm -f "$part"; die "$key: size mismatch (want $size)"; }
  "${TOOL[@]}" s3-etag "$part" "$etag" || { rm -f "$part"; die "$key: content does not match S3 ETag $etag"; }
  "${TOOL[@]}" validate --file "$part" --payload "$payload" --date "$date" --records "$records" \
    || { rm -f "$part"; die "$key: structural CDF check failed"; }
  mv "$part" "$out"
  echo "$etag" > "$ok"
  echo "[$(date -Is)] [$n/$N_FILES] $payload $date ok ($size bytes)"
done < "$RECIPE_DIR/sources.tsv"
[ "$n" = "$N_FILES" ] || die "sources.tsv listed $n files, expected $N_FILES"
count="$(find "$DOWNLOAD_DIR/cdf" -name '*.cdf' -type f | wc -l)"
[ "$count" = "$N_FILES" ] || die "$count CDF files present, expected $N_FILES"

# 4. Record the SHA-256 of every accepted file (content already pinned by ETag).
(cd "$DOWNLOAD_DIR/cdf" && sha256sum -- *.cdf) > "$DOWNLOAD_DIR/meta/sha256.tsv.part"
mv "$DOWNLOAD_DIR/meta/sha256.tsv.part" "$DOWNLOAD_DIR/meta/sha256.tsv"
echo "[$(date -Is)] sha256 of $count files written to meta/sha256.tsv"
echo "[$(date -Is)] download done dataset=$DATASET_ID files=$count bytes=$(du -sb "$DOWNLOAD_DIR" | cut -f1)"
