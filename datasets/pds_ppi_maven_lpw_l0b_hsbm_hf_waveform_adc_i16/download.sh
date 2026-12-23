#!/usr/bin/env bash
# Download the 44 pinned MAVEN LPW L0b HSBM-HF daily CDFs
# (mvn_lpw_l0b_hsbmhf_YYYYMMDD_v02_rNN.cdf; 4 evenly spaced days per month,
# 2015-01-15..2015-11-30, highest rNN; 996,591,628 bytes) and their per-file
# PDS4 labels from the PDS PPI node (bundle urn:nasa:pds:maven.lpw.raw v4.8),
# plus the license evidence. Each label must declare the pinned file name,
# size, MD5 and burst count; each CDF must match that size + MD5 and pass the
# structural check + day policy of scripts/lpw_hsbm.py before it is kept.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="pds_ppi_maven_lpw_l0b_hsbm_hf_waveform_adc_i16"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
BASE="https://pds-ppi.igpp.ucla.edu/data/maven-lpw-raw/data/hsbmhf/"
LICENSE_URL="https://science.data.nasa.gov/about/license"
DATACITE_URL="https://api.datacite.org/dois/10.17189/808y-k296"
USER_AGENT="openzl-public-datasets-maven-lpw/1.0"
SOURCES_SHA256="f89ed2468ea16d9a3b8200f6090a36392721e4c2f8b40bde5e1c4f01e2336ebd"
N_FILES=44

mkdir -p "$DOWNLOAD_DIR/license" "$DOWNLOAD_DIR/labels" "$DOWNLOAD_DIR/cdf" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

export PYTHONDONTWRITEBYTECODE=1
TOOL=(python3 -I "$RECIPE_DIR/scripts/lpw_hsbm.py")
die() { echo "ERROR: $*" >&2; exit 1; }

python3 -I "$RECIPE_DIR/scripts/selftest.py"
[ "$(sha256sum "$RECIPE_DIR/sources.tsv" | cut -d' ' -f1)" = "$SOURCES_SHA256" ] \
  || die "sources.tsv does not match the pinned SHA-256"

# 1. License evidence: NASA Science Data license page (CC0 for NASA-led
#    missions) and the DataCite record of the PDS collection itself
#    (urn:nasa:pds:maven.lpw.raw:data.hsbmhf, rightsIdentifier cc0-1.0).
curl --fail --silent --show-error --location --retry 5 --retry-delay 3 --max-time 300 \
  --max-filesize 5000000 --user-agent "$USER_AGENT" \
  --output "$DOWNLOAD_DIR/license/nasa_science_data_license.html.part" "$LICENSE_URL" < /dev/null
mv "$DOWNLOAD_DIR/license/nasa_science_data_license.html.part" "$DOWNLOAD_DIR/license/nasa_science_data_license.html"
"${TOOL[@]}" check-license "$DOWNLOAD_DIR/license/nasa_science_data_license.html"
curl --fail --silent --show-error --location --retry 5 --retry-delay 3 --max-time 120 \
  --max-filesize 2000000 --user-agent "$USER_AGENT" \
  --output "$DOWNLOAD_DIR/license/datacite_10.17189_808y-k296.json.part" "$DATACITE_URL" < /dev/null
mv "$DOWNLOAD_DIR/license/datacite_10.17189_808y-k296.json.part" "$DOWNLOAD_DIR/license/datacite_10.17189_808y-k296.json"
"${TOOL[@]}" check-datacite "$DOWNLOAD_DIR/license/datacite_10.17189_808y-k296.json"

# 2. Liveness: one-byte range GET of the first pinned CDF.
first_rel="$(sed -n 2p "$RECIPE_DIR/sources.tsv" | cut -f3)"
code="$(curl --silent --location --output /dev/null --write-out '%{http_code}' --range 0-0 \
  --max-time 60 --retry 3 --user-agent "$USER_AGENT" "$BASE$first_rel" < /dev/null || true)"
[ "$code" = "206" ] || die "liveness check of $BASE$first_rel returned HTTP $code"

# 3. Per day: PDS4 label (10 KB) then the CDF (0.2-94 MB; resumable; kept as
#    .part until size + MD5 + structural check pass). validate exit 2 = the
#    file is a valid HSBM-HF CDF but the day policy drops it; it is kept and
#    build.sh/verify.sh record the drop.
n=0
while IFS=$'\t' read -r day revision rel size md5 bursts; do
  [ "$day" = "day" ] && continue
  n=$((n + 1))
  name="$(basename "$rel")"
  label="$DOWNLOAD_DIR/labels/${name%.cdf}.xml"
  out="$DOWNLOAD_DIR/cdf/$name"
  ok="$out.ok"
  if [ -f "$out" ] && [ -f "$ok" ] && [ -f "$label" ] && [ "$(stat -c %s "$out")" = "$size" ] \
     && [ "$(cat "$ok")" = "$md5" ]; then
    continue
  fi
  rm -f "$ok"
  curl --fail --silent --show-error --location --retry 5 --retry-delay 5 --retry-all-errors \
    --max-time 300 --max-filesize 1000000 --user-agent "$USER_AGENT" \
    --output "$label.part" "$BASE${rel%.cdf}.xml" < /dev/null
  "${TOOL[@]}" check-label "$label.part" "$rel" "$size" "$md5" "$bursts" \
    || { rm -f "$label.part"; die "$day: PDS4 label does not match the pin"; }
  mv "$label.part" "$label"
  part="$out.part"
  [ -f "$out" ] && mv "$out" "$part"
  if [ -f "$part" ] && [ "$(stat -c %s "$part")" -gt "$size" ]; then rm -f "$part"; fi
  if [ ! -f "$part" ] || [ "$(stat -c %s "$part")" -lt "$size" ]; then
    curl --fail --silent --show-error --location --continue-at - \
      --retry 10 --retry-delay 5 --retry-all-errors \
      --connect-timeout 60 --speed-limit 1024 --speed-time 120 \
      --user-agent "$USER_AGENT" --output "$part" "$BASE$rel" < /dev/null
  fi
  [ "$(stat -c %s "$part")" = "$size" ] || { rm -f "$part"; die "$day: size mismatch (want $size)"; }
  "${TOOL[@]}" md5 "$part" "$md5" || { rm -f "$part"; die "$day: MD5 does not match the label ($md5)"; }
  rc=0
  "${TOOL[@]}" validate --file "$part" --day "$day" --bursts "$bursts" > /dev/null || rc=$?
  if [ "$rc" = "2" ]; then
    echo "[$(date -Is)] $day: valid CDF; day policy will drop this day in build.sh"
  elif [ "$rc" != "0" ]; then
    rm -f "$part"; die "$day: structural CDF check failed"
  fi
  mv "$part" "$out"
  echo "$md5" > "$ok"
  echo "[$(date -Is)] [$n/$N_FILES] $day ok ($size bytes, $bursts bursts)"
done < "$RECIPE_DIR/sources.tsv"
[ "$n" = "$N_FILES" ] || die "sources.tsv listed $n days, expected $N_FILES"
count="$(find "$DOWNLOAD_DIR/cdf" -name '*.cdf' -type f | wc -l)"
[ "$count" = "$N_FILES" ] || die "$count CDF files present, expected $N_FILES"

echo "[$(date -Is)] download done dataset=$DATASET_ID files=$count bytes=$(du -sb "$DOWNLOAD_DIR" | cut -f1)"
