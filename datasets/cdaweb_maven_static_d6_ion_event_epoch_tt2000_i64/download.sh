#!/usr/bin/env bash
# Download the 106 pinned MAVEN STATIC Level-2 direct-event daily CDFs
# (mvn_sta_l2_d6-events_YYYYMMDD_v02_rNN.cdf; latest rNN per day; 2015-2025,
# files >= 1,000,000 bytes, every 36th eligible day; 420,021,664 bytes) from
# NASA GSFC's public HelioCloud bucket (SPDF CDAWeb holdings), plus the license
# evidence. Each file must match its pinned size and S3 ETag (single-part MD5)
# and pass the structural CDF check of scripts/maven_d6.py before it is kept.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="cdaweb_maven_static_d6_ion_event_epoch_tt2000_i64"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
BUCKET="https://gov-nasa-hdrl-data1.s3.amazonaws.com/"
LICENSE_URL="https://science.data.nasa.gov/about/license"
DATACITE_URL="https://api.datacite.org/dois/10.17189/1517756"
USER_AGENT="openzl-public-datasets-maven-static/1.0"
SOURCES_SHA256="1f15577f5ea9defc140762ecfe4cf64cca04b9999a0ee17aa8d791038708f0fc"
N_FILES=106

mkdir -p "$DOWNLOAD_DIR/license" "$DOWNLOAD_DIR/days" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

export PYTHONDONTWRITEBYTECODE=1
TOOL=(python3 -I "$RECIPE_DIR/scripts/maven_d6.py")
die() { echo "ERROR: $*" >&2; exit 1; }

python3 -I "$RECIPE_DIR/scripts/selftest.py"
[ "$(sha256sum "$RECIPE_DIR/sources.tsv" | cut -d' ' -f1)" = "$SOURCES_SHA256" ] \
  || die "sources.tsv does not match the pinned SHA-256"

# 1. License evidence: NASA Science Data license page (CC0 for NASA-led
#    missions) and the DataCite record of the PDS STATIC raw-event collection
#    (urn:nasa:pds:maven.static.c:data.d6_events, rightsIdentifier cc0-1.0).
curl --fail --silent --show-error --location --retry 5 --retry-delay 3 --max-time 300 \
  --max-filesize 5000000 --user-agent "$USER_AGENT" \
  --output "$DOWNLOAD_DIR/license/nasa_science_data_license.html.part" "$LICENSE_URL" < /dev/null
mv "$DOWNLOAD_DIR/license/nasa_science_data_license.html.part" "$DOWNLOAD_DIR/license/nasa_science_data_license.html"
"${TOOL[@]}" check-license "$DOWNLOAD_DIR/license/nasa_science_data_license.html"
curl --fail --silent --show-error --location --retry 5 --retry-delay 3 --max-time 120 \
  --max-filesize 2000000 --user-agent "$USER_AGENT" \
  --output "$DOWNLOAD_DIR/license/datacite_10.17189_1517756.json.part" "$DATACITE_URL" < /dev/null
mv "$DOWNLOAD_DIR/license/datacite_10.17189_1517756.json.part" "$DOWNLOAD_DIR/license/datacite_10.17189_1517756.json"
"${TOOL[@]}" check-datacite "$DOWNLOAD_DIR/license/datacite_10.17189_1517756.json"

# 2. Liveness: one-byte range GET of the first pinned object.
first_key="$(sed -n 2p "$RECIPE_DIR/sources.tsv" | cut -f3)"
code="$(curl --silent --location --output /dev/null --write-out '%{http_code}' --range 0-0 \
  --max-time 60 --retry 3 --user-agent "$USER_AGENT" "$BUCKET$first_key" < /dev/null || true)"
[ "$code" = "206" ] || die "liveness check of $BUCKET$first_key returned HTTP $code"

# 3. Daily files (1.0-6.6 MB each; resumable; .part until size + MD5 + CDF check pass).
#    validate exit 2 = the file is a valid d6-events CDF but build.sh's record
#    policy will drop the day; it is kept (build/verify record the drop).
n=0
while IFS=$'\t' read -r day revision key size etag _lm; do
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
  rc=0
  "${TOOL[@]}" validate --file "$part" --day "$day" --revision "$revision" > /dev/null || rc=$?
  if [ "$rc" = "2" ]; then
    echo "[$(date -Is)] $day: valid CDF; record policy will drop this day in build.sh"
  elif [ "$rc" != "0" ]; then
    rm -f "$part"; die "$day: structural CDF check failed"
  fi
  mv "$part" "$out"
  echo "$etag" > "$ok"
  if [ $((n % 10)) -eq 0 ]; then echo "[$(date -Is)] [$n/$N_FILES] through $day ok"; fi
done < "$RECIPE_DIR/sources.tsv"
[ "$n" = "$N_FILES" ] || die "sources.tsv listed $n days, expected $N_FILES"
count="$(find "$DOWNLOAD_DIR/days" -name '*.cdf' -type f | wc -l)"
[ "$count" = "$N_FILES" ] || die "$count CDF files present, expected $N_FILES"

echo "[$(date -Is)] download done dataset=$DATASET_ID files=$count bytes=$(du -sb "$DOWNLOAD_DIR" | cut -f1)"
