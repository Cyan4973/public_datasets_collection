#!/usr/bin/env bash
# Fetch the Sextant ISO 19115-3 record (license evidence) and the 112 pinned
# left-camera (NNNNNN_01.tif) frames of the 7 Black Sea (Katsiveli platform)
# WASS records listed in frames.tsv: 16 frames per record at list positions
# k*floor(N/16). Directory listings are never re-fetched here (discover.sh
# documents how frames.tsv was resolved). Every frame is checked against its
# pinned size and ETag, then decoded and validated by scripts/wass_tiff.py.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="ifremer_wass_black_sea_stereo_wave_frames_u8"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
SEXTANT_XML="https://sextant.ifremer.fr/geonetwork/srv/api/records/af599f42-2770-4d6d-8209-13f40e2c292f/formatters/xml"
USER_AGENT="openzl-public-datasets-wass-black-sea/1.0"

mkdir -p "$DOWNLOAD_DIR/metadata" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

die() {
  echo "ERROR: $*" >&2
  exit 1
}

export PYTHONDONTWRITEBYTECODE=1
python3 -I "$RECIPE_DIR/scripts/selftest.py"

# 1. License evidence: the live Sextant metadata record must still carry the
#    CC BY 4.0 constraint, the dataset title, DOI and distribution URL.
meta="$DOWNLOAD_DIR/metadata/sextant_af599f42.xml"
curl --fail --silent --show-error --location --retry 5 --retry-delay 5 --retry-all-errors \
  --max-time 300 --max-filesize 5000000 --user-agent "$USER_AGENT" \
  --output "$meta.part" "$SEXTANT_XML" < /dev/null
mv "$meta.part" "$meta"
for needle in 'xlink:href="https://creativecommons.org/licenses/by/4.0/"' \
  'CC-BY (Creative Commons - Attribution)' \
  'A Data Set of Sea Surface Stereo Images to Resolve Space-Time Wave Fields' \
  'DOI:10.12770/af599f42-2770-4d6d-8209-13f40e2c292f' \
  'https://data-dataref.ifremer.fr/stereo/'; do
  grep -qF "$needle" "$meta" || die "Sextant record lacks: $needle"
done
echo "license ok: CC BY 4.0 (Sextant record af599f42-2770-4d6d-8209-13f40e2c292f)"

# 2. Pinned frames (resumable; stall-based abort, no hard time cap).
fetch_frame() {
  local url="$1" out="$2" size="$3" etag="$4"
  local part="$out.part" hdr="$out.hdr" have attempt
  if [ -f "$out" ]; then
    [ "$(stat -c %s "$out")" = "$size" ] && return 0
    rm -f "$out"
  fi
  mkdir -p "$(dirname "$out")"
  for attempt in 1 2 3 4 5; do
    have=0
    [ -f "$part" ] && have="$(stat -c %s "$part")"
    if [ "$have" -gt "$size" ]; then rm -f "$part"; have=0; fi
    if [ "$have" -lt "$size" ]; then
      rm -f "$hdr"
      if curl --fail --silent --show-error --location -C - \
        --retry 10 --retry-delay 5 --retry-all-errors \
        --speed-limit 1024 --speed-time 120 \
        --user-agent "$USER_AGENT" --dump-header "$hdr" \
        --output "$part" "$url" < /dev/null; then
        got_etag="$(grep -i '^etag:' "$hdr" | tail -n 1 | tr -d '\r' | sed -E 's/^[Ee][Tt][Aa][Gg]: *"?([^"]*)"?$/\1/')"
        [ "$got_etag" = "$etag" ] || die "$url: ETag '$got_etag' != pinned '$etag'"
      else
        echo "curl failed for $url (attempt $attempt), retrying" >&2
        sleep 10
        continue
      fi
    fi
    if [ "$(stat -c %s "$part")" = "$size" ]; then
      mv "$part" "$out"
      rm -f "$hdr"
      return 0
    fi
  done
  die "$url: could not obtain $size bytes"
}

n=0
while IFS=$'\t' read -r campaign record _n_left _step _k frame url size etag _lm; do
  [ "$campaign" != "campaign" ] || continue
  case "$campaign" in BS_2011|BS_2013) ;; *) die "unexpected campaign $campaign" ;; esac
  case "$frame" in [0-9][0-9][0-9][0-9][0-9][0-9]) ;; *) die "bad frame name $frame" ;; esac
  fetch_frame "$url" "$DOWNLOAD_DIR/$campaign/$record/${frame}_01.tif" "$size" "$etag"
  n=$((n + 1))
done < "$RECIPE_DIR/frames.tsv"
[ "$n" = 112 ] || die "expected 112 frames in frames.tsv, got $n"
echo "frames present=$n"

# 3. Semantic validation: exact campaign TIFF layout, strip-table decode,
#    non-degenerate content, unique payloads, pinned SHA-256 of every
#    frame (sha256.tsv); writes inventory.tsv with SHA-256 per frame.
python3 -I "$RECIPE_DIR/scripts/wass_tiff.py" inventory --download-dir "$DOWNLOAD_DIR" --recipe-dir "$RECIPE_DIR"

echo "[$(date -Is)] download done dataset=$DATASET_ID bytes=$(du -sb "$DOWNLOAD_DIR" | cut -f1)"
