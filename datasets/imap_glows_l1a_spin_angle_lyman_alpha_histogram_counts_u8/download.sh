#!/usr/bin/env bash
# Download the 66 pinned IMAP GLOWS L1A histogram CDFs
# (imap_glows_l1a_hist_<date>-repoint<NNNNN>_v001.mmmm.cdf; one file per
# pointing, the highest v001 minor version listed on 2026-12-22; every 3rd of
# the 198 science-HV pointings 128..326, starting at index 1; 174,247,854
# bytes) from the IMAP Science Data Center, plus license evidence.
# Every file request goes through https://api.imap-mission.com/download/<file_path>,
# which answers with a fresh 302 to a presigned (24 h) public S3 URL; curl -L
# follows it on every run, so resumed transfers never reuse an expired URL.
# The presigned target rejects HEAD, so liveness uses a one-byte range GET.
# Each file must match its pinned size and S3 ETag (single-part MD5) and pass
# the structural CDF check of scripts/glows_hist.py before it is kept.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="imap_glows_l1a_spin_angle_lyman_alpha_histogram_counts_u8"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
API="https://api.imap-mission.com"
QUERY_URL="$API/query?instrument=glows&data_level=l1a&descriptor=hist"
LICENSE_URL="https://science.data.nasa.gov/about/license"
SPASE_URL="https://spase-metadata.org/NASA/NumericalData/IMAP/MAG/L2/Burst/SRF/PT0.015625S.html"
USER_AGENT="openzl-public-datasets-imap-glows/1.0"
SOURCES_SHA256="1fa7cd7800fdb2d846073ebb2f17ba95910fd708024cdb666106bca53a2ac0cb"
N_FILES=66

mkdir -p "$DOWNLOAD_DIR/license" "$DOWNLOAD_DIR/meta" "$DOWNLOAD_DIR/pointings" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

export PYTHONDONTWRITEBYTECODE=1
TOOL=(python3 -I "$RECIPE_DIR/scripts/glows_hist.py")
die() { echo "ERROR: $*" >&2; exit 1; }

python3 -I "$RECIPE_DIR/scripts/selftest.py"
[ "$(sha256sum "$RECIPE_DIR/sources.tsv" | cut -d' ' -f1)" = "$SOURCES_SHA256" ] \
  || die "sources.tsv does not match the pinned SHA-256"

# 1. License evidence: NASA Science Data license page (CC0 for NASA-led
#    missions) and a SPASE record of an IMAP product listing CC0-1.0.
fetch_small() {  # url out max_bytes
  curl --fail --silent --show-error --location --retry 5 --retry-delay 3 --max-time 300 \
    --max-filesize "$3" --user-agent "$USER_AGENT" --output "$2.part" "$1" < /dev/null
  mv "$2.part" "$2"
}
fetch_small "$LICENSE_URL" "$DOWNLOAD_DIR/license/nasa_science_data_license.html" 5000000
"${TOOL[@]}" check-license "$DOWNLOAD_DIR/license/nasa_science_data_license.html"
fetch_small "$SPASE_URL" "$DOWNLOAD_DIR/license/spase_imap_mag_l2_burst_srf.html" 5000000
"${TOOL[@]}" check-spase "$DOWNLOAD_DIR/license/spase_imap_mag_l2_burst_srf.html"

# 2. SDC listing: every pinned file must still be listed with released=true.
#    The query endpoint rate-limits bursts (non-JSON bodies), so retry with
#    growing pauses and require valid JSON.
ok=0
for attempt in 1 2 3 4 5 6; do
  if fetch_small "$QUERY_URL" "$DOWNLOAD_DIR/meta/query.json" 20000000 \
     && "${TOOL[@]}" check-query "$DOWNLOAD_DIR/meta/query.json" "$RECIPE_DIR"; then
    ok=1; break
  fi
  echo "[$(date -Is)] query attempt $attempt failed or invalid; retrying"
  sleep $((attempt * 15))
done
[ "$ok" = 1 ] || die "SDC query did not confirm the pinned released files"

# 3. Liveness: one-byte range GET (through the redirect) of the first pinned file.
first_path="$(sed -n 2p "$RECIPE_DIR/sources.tsv" | cut -f4)"
code="$(curl --silent --location --output /dev/null --write-out '%{http_code}' --range 0-0 \
  --max-time 60 --retry 3 --user-agent "$USER_AGENT" "$API/download/$first_path" < /dev/null || true)"
[ "$code" = "206" ] || die "liveness check of $API/download/$first_path returned HTTP $code"

# 4. Pointing files (1.4-2.8 MB each; resumable; .part until size + MD5 + CDF
#    check pass). validate exit 2 = valid GLOWS hist CDF whose pointing
#    build.sh's policy will drop; it is kept (build/verify record the drop).
n=0
while IFS=$'\t' read -r rp day version path size etag _lm; do
  [ "$rp" = "repointing" ] && continue
  n=$((n + 1))
  out="$DOWNLOAD_DIR/pointings/$(basename "$path")"
  ok="$out.ok"
  if [ -f "$out" ] && [ -f "$ok" ] && [ "$(stat -c %s "$out")" = "$size" ] && [ "$(cat "$ok")" = "$etag" ]; then
    continue
  fi
  rm -f "$ok"
  part="$out.part"
  [ -f "$out" ] && mv "$out" "$part"
  if [ -f "$part" ] && [ "$(stat -c %s "$part")" -gt "$size" ]; then rm -f "$part"; fi
  if [ ! -f "$part" ] || [ "$(stat -c %s "$part")" -lt "$size" ]; then
    sleep 2   # pace requests to the SDC API
    curl --fail --silent --show-error --location --continue-at - \
      --retry 10 --retry-delay 5 --retry-all-errors \
      --connect-timeout 60 --speed-limit 1024 --speed-time 120 \
      --user-agent "$USER_AGENT" --output "$part" "$API/download/$path" < /dev/null
  fi
  [ "$(stat -c %s "$part")" = "$size" ] || { rm -f "$part"; die "$rp: size mismatch (want $size)"; }
  "${TOOL[@]}" md5 "$part" "$etag" || { rm -f "$part"; die "$rp: content does not match S3 ETag $etag"; }
  rc=0
  "${TOOL[@]}" validate --file "$part" --repointing "$rp" --day "$day" --version "$version" || rc=$?
  if [ "$rc" = "2" ]; then
    echo "[$(date -Is)] $rp: valid CDF; pointing policy will drop it in build.sh"
  elif [ "$rc" != "0" ]; then
    rm -f "$part"; die "$rp: structural CDF check failed"
  fi
  mv "$part" "$out"
  echo "$etag" > "$ok"
  echo "[$(date -Is)] [$n/$N_FILES] repoint $rp ($day $version) ok"
done < "$RECIPE_DIR/sources.tsv"
[ "$n" = "$N_FILES" ] || die "sources.tsv listed $n pointings, expected $N_FILES"
count="$(find "$DOWNLOAD_DIR/pointings" -name '*.cdf' -type f | wc -l)"
[ "$count" = "$N_FILES" ] || die "$count CDF files present, expected $N_FILES"

echo "[$(date -Is)] download done dataset=$DATASET_ID files=$count bytes=$(du -sb "$DOWNLOAD_DIR" | cut -f1)"
