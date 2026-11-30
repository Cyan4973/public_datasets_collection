#!/usr/bin/env bash
# Download the FoMo LICENSE.txt and the pinned Navtech CIR-304H radar scan
# PNGs (2 per trajectory, keys/sizes/ETags in scripts/fomo_pins.py) from the
# public anonymous AWS Open Data bucket s3://fomo-dataset (us-west-2).
# Every PNG is checked against its pinned size and MD5 (= single-part S3 ETag)
# and fully decoded (IHDR 6859x400 gray8, CRCs, exact inflate length,
# Oxford metadata columns) before it is accepted.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="fomo_navtech_cir304h_radar_polar_u8"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
SCRIPTS="$RECIPE_DIR/scripts"
BUCKET="https://fomo-dataset.s3.amazonaws.com"
UA="openzl-public-datasets-fomo/1.0"
export PYTHONDONTWRITEBYTECODE=1

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

size_of() { stat -L -c %s "$1"; }

# Liveness: one-byte range GET with -L.
curl -fsSL --retry 5 --retry-delay 5 --max-time 60 -r 0-0 -o /dev/null -A "$UA" "$BUCKET/LICENSE.txt" \
  || { echo "FATAL: bucket not reachable" >&2; exit 1; }

# 1. Licence evidence (small file, pinned SHA-256).
LIC_SHA="$(python3 -c "import sys; sys.path.insert(0, '$SCRIPTS'); import fomo_pins; print(fomo_pins.LICENSE_SHA256)")"
lic="$DOWNLOAD_DIR/LICENSE.txt"
rm -f "$lic.part"
curl -fsSL --retry 5 --retry-delay 5 --max-time 120 --max-filesize 100000 -A "$UA" -o "$lic.part" "$BUCKET/LICENSE.txt"
got="$(sha256sum "$lic.part" | awk '{print $1}')"
if [ "$got" != "$LIC_SHA" ] || ! grep -q "Creative Commons Attribution 4.0 International" "$lic.part"; then
  echo "FATAL: LICENSE.txt changed (sha256 $got, pinned $LIC_SHA); re-check the licence" >&2
  rm -f "$lic.part"
  exit 1
fi
mv "$lic.part" "$lic"
echo "license ok sha256=$got"

# 2. Pinned scans.
mapfile -t SCANS < <(python3 -c "
import sys; sys.path.insert(0, '$SCRIPTS'); import fomo_pins
for k, s, e in fomo_pins.SCANS: print(k, s, e)")
echo "pinned_scans=${#SCANS[@]}"
[ "${#SCANS[@]}" -gt 0 ] || { echo "FATAL: no pinned scans" >&2; exit 1; }

n=0
for line in "${SCANS[@]}"; do
  read -r key size etag <<<"$line"
  n=$((n + 1))
  rel="${key#data/}"                     # <dep>/<traj>/navtech/<ts>.png
  dest="$DOWNLOAD_DIR/${rel%%/navtech/*}/${rel##*/}"
  mkdir -p "$(dirname "$dest")"
  if [ -f "$dest" ] && [ "$(size_of "$dest")" = "$size" ] && [ "$(md5sum "$dest" | awk '{print $1}')" = "$etag" ]; then
    echo "[$n/${#SCANS[@]}] cache_hit $rel"
    continue
  fi
  rm -f "$dest"
  part="$dest.part"
  if [ -f "$part" ] && [ "$(size_of "$part")" -gt "$size" ]; then rm -f "$part"; fi
  ok=0
  if [ -f "$part" ] && [ "$(size_of "$part")" = "$size" ]; then ok=1; fi
  for attempt in 1 2 3 4 5; do
    [ "$ok" = 1 ] && break
    if curl -fL -C - --retry 10 --retry-delay 5 --speed-limit 1024 --speed-time 120 \
         --max-filesize $((size + 1)) -sS -A "$UA" -o "$part" "$BUCKET/$key"; then
      ok=1; break
    fi
    echo "curl failed for $key (attempt $attempt); retrying"
    if [ -f "$part" ] && [ "$(size_of "$part")" -ge "$size" ]; then rm -f "$part"; fi
    sleep 5
  done
  [ "$ok" = 1 ] || { echo "FATAL: could not fetch $key; re-run to resume" >&2; exit 1; }
  if ! python3 "$SCRIPTS/fomo_build.py" check "$part" "$key" "$size" "$etag"; then
    echo "FATAL: $key failed validation; removed" >&2
    rm -f "$part"
    exit 1
  fi
  mv "$part" "$dest"
  echo "[$n/${#SCANS[@]}] downloaded $rel bytes=$size"
done

echo "[$(date -Is)] download done dataset=$DATASET_ID scans=${#SCANS[@]} bytes=$(du -sb "$DOWNLOAD_DIR" | awk '{print $1}')"
