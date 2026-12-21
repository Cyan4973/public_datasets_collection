#!/usr/bin/env bash
# Fetch the pinned ENHD ver. 2.0 network-attribute CSV (513,270,898 B) plus
# its FGDC metadata and version history from ScienceBase item
# 63cb311ed34e06fef14f40a3 (doi:10.5066/P976XCVT).
#
# ScienceBase file/get ignores HTTP Range (verified 2026-12-20: a bounded
# range request returns 200 with the full Content-Length), so curl -C -
# cannot resume. Each attempt restarts the transfer from byte 0 into a fresh
# .part file; stalls are detected with --speed-limit/--speed-time (no
# --max-time on the big file). Liveness is a HEAD request.
# Validation: exact size + ScienceBase-published MD5 for every file, exact
# CSV header line, FGDC accconst/useconst text, pinned sha256.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="usgs_enhd_nhdplusv2_flowline_drainage_area_pathlength_f64"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
UA="openzl-public-datasets-usgs-enhd-download/1.0"
BASE="https://www.sciencebase.gov/catalog/file/get/63cb311ed34e06fef14f40a3?f=__disk__"
MAX_ATTEMPTS=6

# name|disk path (url-encoded)|size|md5
FILES=(
  "enhd_nwm_network.xml|74%2F32%2Ffe%2F7432feffda79f90b96b63db62549c286c20085ab|47835|dbabcb91c83a24c227f96d8f4468aa3c"
  "enhd_nhdplusatts_version_history.txt|18%2F25%2F32%2F182532d4c3b369a7a77313f7a2f834bc3e49bd19|1191|1ef1324bbe783f6174ebd846fd4d54ef"
  "enhd_nhdplusatts.csv|d5%2Fec%2F29%2Fd5ec2978158cd171f3b8e72cb46ffde0b305a06c|513270898|184afe5acbe0bcef6ac7730893d0e80e"
)

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

# remove anything not declared (stale partials of other names)
for f in "$DOWNLOAD_DIR"/*; do
  [[ -e "$f" ]] || continue
  b="$(basename "$f")"
  keep=0
  for spec in "${FILES[@]}"; do
    n="${spec%%|*}"
    [[ "$b" == "$n" || "$b" == "$n.part" ]] && keep=1
  done
  (( keep )) || { echo "removing undeclared $f"; rm -f "$f"; }
done

valid() { # path size md5
  [[ -f "$1" ]] && [[ "$(stat -c %s "$1")" == "$2" ]] && echo "$3  $1" | md5sum --check --status
}

# liveness: HEAD on the license metadata (Range is not honoured here)
first="${FILES[0]}"; IFS='|' read -r _ disk _ _ <<<"$first"
curl -fsSIL --max-time 60 --retry 5 --retry-delay 10 -A "$UA" -o /dev/null "$BASE$disk"
echo "liveness_ok"

for spec in "${FILES[@]}"; do
  IFS='|' read -r name disk size md5 <<<"$spec"
  target="$DOWNLOAD_DIR/$name"
  if valid "$target" "$size" "$md5"; then
    echo "cache_hit $name bytes=$size"
    continue
  fi
  rm -f "$target"
  attempt=0
  while :; do
    attempt=$((attempt + 1))
    (( attempt <= MAX_ATTEMPTS )) || { echo "giving up on $name after $MAX_ATTEMPTS attempts" >&2; exit 1; }
    # full restart: the server ignores Range, so a partial file is useless
    rm -f "$target.part"
    echo "[$(date -Is)] fetch $name expected_bytes=$size attempt=$attempt"
    if curl -fL --connect-timeout 30 --retry 3 --retry-delay 10 \
        --speed-limit 1024 --speed-time 120 -A "$UA" -sS \
        -o "$target.part" "$BASE$disk"; then
      if valid "$target.part" "$size" "$md5"; then
        mv "$target.part" "$target"
        break
      fi
      got="$(stat -c %s "$target.part" 2>/dev/null || echo 0)"
      echo "invalid payload for $name (bytes=$got, expected $size, md5 check failed); restarting" >&2
    else
      echo "curl failed for $name; restarting" >&2
    fi
    rm -f "$target.part"
    sleep $((10 * attempt))
  done
  echo "fetched $name bytes=$size md5=$md5"
done

meta="$DOWNLOAD_DIR/enhd_nwm_network.xml"
grep -q "<accconst>None.  Please see 'Distribution Info' for details.</accconst>" "$meta" \
  || { echo "metadata lacks accconst None" >&2; exit 1; }
grep -q "<useconst>None.  Users are advised" "$meta" || { echo "metadata lacks useconst None" >&2; exit 1; }
grep -q "<attrlabl>totdasqkm</attrlabl>" "$meta" || { echo "metadata lacks totdasqkm attribute" >&2; exit 1; }
grep -q "<attrlabl>pathlength</attrlabl>" "$meta" || { echo "metadata lacks pathlength attribute" >&2; exit 1; }
grep -q "Version 2.0 revised and posted online February 2023" "$DOWNLOAD_DIR/enhd_nhdplusatts_version_history.txt" \
  || { echo "version history is not ver. 2.0" >&2; exit 1; }
echo "license_metadata_ok"

python3 -I "$RECIPE_DIR/scripts/enhd_build.py" check-header --path "$DOWNLOAD_DIR/enhd_nhdplusatts.csv"

# sha256 pinned from the first validated download (2026-12-20)
sha256sum --check --strict <<EOF_SHA
8256f0dac8a7f0433325806c468a2c5258e2b01b01a3927c015fa2a298937642  $DOWNLOAD_DIR/enhd_nwm_network.xml
88ed2f258514506d0fbe7496f05f328b86a8b40d4eb1bf453722de74ee37b592  $DOWNLOAD_DIR/enhd_nhdplusatts_version_history.txt
07d3dbe726916da673a15137b4690db9ac35fa1b132e82f451767c61120a47b8  $DOWNLOAD_DIR/enhd_nhdplusatts.csv
EOF_SHA
echo "[$(date -Is)] download done dataset=$DATASET_ID"
