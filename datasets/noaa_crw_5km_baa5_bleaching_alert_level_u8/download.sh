#!/usr/bin/env bash
# Download the 36 pinned NOAA Coral Reef Watch v3.1 daily global 5 km
# Bleaching Alert Area (eight categories, BAA5) netCDF files (every 20th day,
# 2024-01-01 .. 2025-12-01) listed in scripts/files.tsv, plus their official .md5 sidecars, from the NESDIS STAR
# public HTTPS archive.  Anonymous, resumable.  Every .nc must match its
# pinned size and MD5 (and the sidecar must state the same MD5); the table
# itself is pinned by SHA-256 in scripts/crw_baa5.py.  Finally every file is
# decoded and its metadata, value set {0..7, 251}, mask cross-check and value
# policy are checked.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in
  /*) DATA_ROOT="$DATA_DIR" ;;
  *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;;
esac
DATASET_ID="noaa_crw_5km_baa5_bleaching_alert_level_u8"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
BASE_URL="https://www.star.nesdis.noaa.gov/pub/socd/mecb/crw/data/5km/v3.1_op/nc/v1.0/daily/baa5"
MAX_PASSES=6
UA="openzl-public-datasets-crw/1.0"
PY="$RECIPE_DIR/scripts/crw_baa5.py"
INV="$RECIPE_DIR/scripts/files.tsv"

mkdir -p "$DOWNLOAD_DIR/nc" "$DOWNLOAD_DIR/md5" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

# Liveness: one-byte range GET on the first pinned file.
first_date="$(awk -F'\t' 'NR==2{print $1}' "$INV")"
first_file="$(awk -F'\t' 'NR==2{print $2}' "$INV")"
curl -fsSL --retry 5 --retry-delay 5 --retry-all-errors --max-time 60 -r 0-0 -o /dev/null \
  --user-agent "$UA" "$BASE_URL/${first_date:0:4}/$first_file"

# Official .md5 sidecars (61 bytes each).
tail -n +2 "$INV" | while IFS=$'\t' read -r date name size md5; do
  side="$DOWNLOAD_DIR/md5/$name.md5"
  if [ -s "$side" ]; then continue; fi
  curl -fsSL --retry 10 --retry-delay 5 --retry-all-errors --connect-timeout 30 --max-time 120 \
    --user-agent "$UA" -o "$side.part" "$BASE_URL/${date:0:4}/$name.md5"
  mv "$side.part" "$side"
done
python3 "$PY" check-sidecars --downloads "$DOWNLOAD_DIR"

CONFIG="$DOWNLOAD_DIR/curl_nc.cfg"
done_ok=0
for pass in $(seq 1 "$MAX_PASSES"); do
  python3 "$PY" plan --downloads "$DOWNLOAD_DIR" --base-url "$BASE_URL" --config "$CONFIG"
  pending="$(grep -c '^url = ' "$CONFIG" || true)"
  if [ "$pending" = "0" ]; then
    echo "all files present and valid after pass=$pass"
    done_ok=1
    break
  fi
  echo "[$(date -Is)] pass=$pass fetching=$pending"
  curl --fail --silent --show-error --location \
    --retry 10 --retry-delay 5 --retry-all-errors \
    --connect-timeout 30 --speed-limit 1024 --speed-time 120 \
    --continue-at - --parallel --parallel-max 4 \
    --user-agent "$UA" --config "$CONFIG" || echo "curl reported failures on pass=$pass; revalidating"
done
if [ "$done_ok" != "1" ]; then
  python3 "$PY" plan --downloads "$DOWNLOAD_DIR" --base-url "$BASE_URL" --config "$CONFIG"
  if [ "$(grep -c '^url = ' "$CONFIG" || true)" != "0" ]; then
    echo "FATAL: still incomplete after $MAX_PASSES passes" >&2
    exit 1
  fi
fi
rm -f "$CONFIG"

# Semantic check: every file decodes to a 3600x7200 uint8 BAA5 grid with the
# expected attributes (eight-category title, valid 0..7, _FillValue 251,
# license), only codes {0..7, 251}, fill == mask != 0, and the value policy.
python3 "$PY" check-downloads --downloads "$DOWNLOAD_DIR"

echo "[$(date -Is)] download done dataset=$DATASET_ID"
