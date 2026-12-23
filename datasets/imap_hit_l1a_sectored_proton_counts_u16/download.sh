#!/usr/bin/env bash
# Download all 166 pinned IMAP HIT L1A counts-sectored daily CDFs
# (imap_hit_l1a_counts-sectored_YYYYMMDD_vMMM.mmmm.cdf; highest version per day
# as of 2026-12-23; every released day 2026-05-19..2026-10-31; 63,760,481
# bytes) from the IMAP Science Data Center, plus license evidence.
# Every request goes through https://api.imap-mission.com/download/<file_path>,
# which answers with a fresh 302 to a presigned (24 h) public S3 URL; curl -L
# follows it on every run, so resumed transfers never reuse an expired URL.
# Each file must match its pinned size and S3 ETag (single-part MD5) and pass
# the full structural/value check of scripts/hit_sectored.py (complete H
# blocks only, minute counter consistent with epoch across telemetry gaps,
# values 0..8191) before it is kept.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="imap_hit_l1a_sectored_proton_counts_u16"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
API="https://api.imap-mission.com"
LICENSE_URL="https://science.data.nasa.gov/about/license"
SPASE_URL="https://spase-metadata.org/NASA/NumericalData/IMAP/MAG/L2/Burst/SRF/PT0.015625S.html"
USER_AGENT="openzl-public-datasets-imap-hit/1.0"
SOURCES_SHA256="639e87151627ac5d2e2df6ca89bdde90cf8f3ebcc4dd3fab464139658824c8af"
N_FILES=166

mkdir -p "$DOWNLOAD_DIR/license" "$DOWNLOAD_DIR/days" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

export PYTHONDONTWRITEBYTECODE=1
TOOL=(python3 -I "$RECIPE_DIR/scripts/hit_sectored.py")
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

# 2. Liveness: one-byte range GET (through the redirect) of the first pinned file.
first_path="$(sed -n 2p "$RECIPE_DIR/sources.tsv" | cut -f3)"
code="$(curl --silent --location --output /dev/null --write-out '%{http_code}' --range 0-0 \
  --max-time 60 --retry 3 --user-agent "$USER_AGENT" "$API/download/$first_path" < /dev/null || true)"
[ "$code" = "206" ] || die "liveness check of $API/download/$first_path returned HTTP $code"

# 3. Daily files (0.2-1.3 MB each; resumable; .part until size + MD5 + CDF check pass).
n=0
while IFS=$'\t' read -r day version path size etag _lm; do
  [ "$day" = "day" ] && continue
  n=$((n + 1))
  out="$DOWNLOAD_DIR/days/$(basename "$path")"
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
      --user-agent "$USER_AGENT" --output "$part" "$API/download/$path" < /dev/null
  fi
  [ "$(stat -c %s "$part")" = "$size" ] || { rm -f "$part"; die "$day: size mismatch (want $size)"; }
  "${TOOL[@]}" md5 "$part" "$etag" || { rm -f "$part"; die "$day: content does not match S3 ETag $etag"; }
  # A file with the pinned MD5 that fails the semantic check is kept as .part
  # (not re-fetched) so the failure can be inspected; the run still fails.
  "${TOOL[@]}" validate --file "$part" --day "$day" --version "$version" \
    || die "$day: structural/value check failed (see message above); payload left at $part"
  mv "$part" "$out"
  echo "$etag" > "$ok"
  if [ $((n % 20)) -eq 0 ]; then echo "[$(date -Is)] [$n/$N_FILES] through $day ok"; fi
done < "$RECIPE_DIR/sources.tsv"
[ "$n" = "$N_FILES" ] || die "sources.tsv listed $n days, expected $N_FILES"
count="$(find "$DOWNLOAD_DIR/days" -name '*.cdf' -type f | wc -l)"
[ "$count" = "$N_FILES" ] || die "$count CDF files present, expected $N_FILES"

echo "[$(date -Is)] download done dataset=$DATASET_ID files=$count bytes=$(du -sb "$DOWNLOAD_DIR" | cut -f1)"
