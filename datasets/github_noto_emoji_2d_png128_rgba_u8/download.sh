#!/usr/bin/env bash
# Fetch the frozen list of 1,711 Noto Color Emoji 2D/png/128 PNGs (plus the
# README and 2D/svg/LICENSE licence evidence) from raw.githubusercontent.com
# at the pinned commit, validating every file against its git blob SHA-1 and
# its PNG chunk structure. Re-runs keep validated files and fetch only the
# missing ones. Leftover files named in scripts/excluded.tsv (from an earlier,
# wider list) are ignored, never fetched. No GitHub API calls.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="github_noto_emoji_2d_png128_rgba_u8"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
PNG_DIR="$DOWNLOAD_DIR/png128"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
SCRIPTS="$RECIPE_DIR/scripts"
UA="openzl-public-datasets/1.0"
COMMIT="99701e07d3d1fe1bdbcdb14964547f0fd592966f"
RAW_BASE="https://raw.githubusercontent.com/googlefonts/noto-emoji/$COMMIT"
export PYTHONDONTWRITEBYTECODE=1

mkdir -p "$DOWNLOAD_DIR" "$PNG_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID commit=$COMMIT"

fetch_small() {  # url dest
  rm -f "$2.part"
  curl --fail --silent --show-error --location \
    --retry 8 --retry-delay 5 --retry-all-errors \
    --max-time 120 --max-filesize 1000000 \
    --user-agent "$UA" --output "$2.part" "$1"
  mv "$2.part" "$2"
}

# 1. Licence evidence at the pinned commit (git blob SHA-1 + text checks).
fetch_small "$RAW_BASE/README.md" "$DOWNLOAD_DIR/README.md"
fetch_small "$RAW_BASE/2D/svg/LICENSE" "$DOWNLOAD_DIR/2D_svg_LICENSE"
python3 -I -B "$SCRIPTS/noto.py" check-license "$DOWNLOAD_DIR/README.md" "$DOWNLOAD_DIR/2D_svg_LICENSE"

# 2. The PNGs. One curl process per pass reuses kept-alive connections; a
#    pass that leaves files missing (transient 429/5xx after retries) is
#    followed by another pass over just the missing files.
CONFIG="$DOWNLOAD_DIR/curl_png128.cfg"
for pass in 1 2 3; do
  python3 -I -B "$SCRIPTS/noto.py" curl-config "$SCRIPTS/files.tsv" "$PNG_DIR" "$CONFIG"
  if [ ! -s "$CONFIG" ]; then
    break
  fi
  echo "[$(date -Is)] pass=$pass fetching $(grep -c '^url' "$CONFIG") PNGs"
  set +e
  curl --fail --silent --show-error --location \
    --retry 8 --retry-delay 3 --retry-all-errors \
    --connect-timeout 30 --speed-limit 256 --speed-time 60 \
    --max-filesize 262144 \
    --parallel --parallel-max 4 \
    --user-agent "$UA" --config "$CONFIG"
  rc=$?
  set -e
  echo "[$(date -Is)] pass=$pass curl exit=$rc"
  # Validates *.part files, promotes good ones, deletes bad ones. A non-zero
  # exit here only means files are still missing; the next pass retries them.
  python3 -I -B "$SCRIPTS/noto.py" check-pngs "$SCRIPTS/files.tsv" "$PNG_DIR" "$DOWNLOAD_DIR/png128_census.json" || true
done
rm -f "$CONFIG"

# Final, authoritative validation of all 1,711 files (git blob SHA-1, PNG
# signature, chunk CRCs, IHDR first, no unknown critical chunks, IEND last).
python3 -I -B "$SCRIPTS/noto.py" check-pngs "$SCRIPTS/files.tsv" "$PNG_DIR" "$DOWNLOAD_DIR/png128_census.json"

echo "[$(date -Is)] download done dataset=$DATASET_ID"
