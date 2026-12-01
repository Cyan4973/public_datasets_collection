#!/usr/bin/env bash
# Download the pinned NASA GSFC RL06 v2.0 global mascon HDF5 (OBP-ICE6GD only).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="nasa_gsfc_grace_rl06v2_mascon_ewh_f64"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"

# The filename encodes the solution span; GSFC replaces it when months are
# added. A different file means a recipe update (new pins), not a silent swap.
FILE_NAME="GSFC.glb_.200204_202606_RL06v2.0_OBP-ICE6GD.h5"
URL="https://earth.gsfc.nasa.gov/sites/default/files/geo/$FILE_NAME"
EXPECTED_BYTES=174165410
# Pinned from the first driver download (2026-11-30).
EXPECTED_SHA256="2078d0ac3bce7bd0d6a04ed3160c54399e9148b4332bbfac568e52f198bca3e7"
UA="openzl-public-datasets-gsfc-mascons/1.0"

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID url=$URL"

out="$DOWNLOAD_DIR/$FILE_NAME"
part="$out.part"

check_payload() {
  local path="$1"
  local size
  size="$(stat -c %s "$path")"
  if [ "$size" != "$EXPECTED_BYTES" ]; then
    echo "FATAL: $path is $size bytes, expected $EXPECTED_BYTES" >&2
    return 1
  fi
  if [ "$(head -c 8 "$path" | od -An -tx1 | tr -d ' \n')" != "894844460d0a1a0a" ]; then
    echo "FATAL: $path lacks the HDF5 signature (HTML error page?)" >&2
    return 1
  fi
  local actual
  actual="$(sha256sum "$path" | cut -d' ' -f1)"
  if [ -n "$EXPECTED_SHA256" ] && [ "$actual" != "$EXPECTED_SHA256" ]; then
    echo "FATAL: sha256 $actual != pinned $EXPECTED_SHA256" >&2
    return 1
  fi
  echo "observed_sha256=$actual bytes=$size"
  echo "$actual  $FILE_NAME" > "$DOWNLOAD_DIR/observed.sha256"
  python3 -B "$RECIPE_DIR/scripts/mascons.py" validate --source "$path"
}

if [ -f "$out" ] && [ "${FORCE_DOWNLOAD:-0}" != "1" ]; then
  check_payload "$out"
  echo "cache_hit path=$out"
  echo "[$(date -Is)] download done dataset=$DATASET_ID"
  exit 0
fi
rm -f "$out"

fetch() {
  # $1 = "resume" or "fresh"
  local resume_args=()
  if [ "$1" = "resume" ]; then resume_args=(-C -); else rm -f "$part"; fi
  curl -fL "${resume_args[@]}" --retry 10 --retry-delay 5 --retry-all-errors \
    --speed-limit 1024 --speed-time 120 --max-filesize "$((EXPECTED_BYTES + 1048576))" \
    --user-agent "$UA" -o "$part" "$URL"
}

ok=0
for attempt in 1 2 3; do
  if [ -f "$part" ] && [ "$(stat -c %s "$part")" -gt "$EXPECTED_BYTES" ]; then
    echo "partial file larger than expected; restarting from scratch"
    rm -f "$part"
  fi
  set +e
  fetch resume
  rc=$?
  set -e
  if [ "$rc" = "33" ]; then
    # Server refused byte ranges (it has ignored Range at times): restart.
    echo "server does not support resume (curl 33); fetching from scratch"
    set +e
    fetch fresh
    rc=$?
    set -e
  fi
  if [ "$rc" = "0" ] && [ "$(stat -c %s "$part" 2>/dev/null || echo 0)" = "$EXPECTED_BYTES" ]; then
    ok=1
    break
  fi
  if [ "$rc" = "22" ]; then
    echo "FATAL: HTTP error for $URL (404 means GSFC replaced the file with a newer span; update the recipe pins)" >&2
    exit 1
  fi
  echo "attempt $attempt failed rc=$rc; retrying"
  sleep 10
done
if [ "$ok" != "1" ]; then
  echo "FATAL: download did not complete" >&2
  exit 1
fi

check_payload "$part"
mv "$part" "$out"
echo "[$(date -Is)] download done dataset=$DATASET_ID path=$out"
