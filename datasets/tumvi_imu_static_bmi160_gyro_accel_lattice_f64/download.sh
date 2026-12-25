#!/usr/bin/env bash
# Download the leading 15,000,000 rows (960,000,080 bytes: the 80-byte .npy header
# plus 15e6 x 64-byte rows) of the TUM VI imu-static recording
# dataset-calib-imu-static2.npy (5,117,720,464 bytes, CC BY 4.0), by HTTP Range.
#
#   1. The published .md5 file must equal the pinned md5 of the full file (version pin)
#      and HEAD must report the pinned full size.
#   2. One open-ended range request for bytes <have>-960000079 into a .piece file,
#      repeated until the .part file is complete. Each piece must come back as HTTP 206
#      and is appended to the .part. Re-runs resume from the .part size. Stalls are
#      bounded with --speed-limit/--speed-time; there is no --max-time.
#   3. scripts/check_prefix.py: exact size, exact .npy header, six pinned window sha256s,
#      the full-prefix sha256 once pinned, and a semantic scan (all values finite,
#      timestamps strictly increasing, gyro_x / accel_z on their ADC lattices).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="tumvi_imu_static_bmi160_gyro_accel_lattice_f64"
URL="https://cdn3.vision.in.tum.de/tumvi/imu_static/dataset-calib-imu-static2.npy"
FULL_SIZE=5117720464
FULL_MD5="a1c62269c620a77b7c4b902887a26f54"
PREFIX_BYTES=960000080
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
OUT="$DOWNLOAD_DIR/dataset-calib-imu-static2.npy.prefix_rows15000000"
PART="$OUT.part"
PIECE="$OUT.piece"
UA="openzl-public-datasets/1.0 ($DATASET_ID)"
export PYTHONDONTWRITEBYTECODE=1

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

# ------------------------------------------------------------ version pins
md5_line="$(curl -fsSL --retry 5 --retry-delay 5 --connect-timeout 30 --max-time 120 \
  --max-filesize 1024 --user-agent "$UA" "$URL.md5" | tr -d '\r')"
[[ "$md5_line" == "$FULL_MD5  dataset-calib-imu-static2.npy" ]] \
  || { echo "FATAL: published md5 file changed: '$md5_line'" >&2; exit 1; }
remote_size="$(curl -fsSIL --retry 5 --retry-delay 5 --connect-timeout 30 --max-time 120 \
  --user-agent "$UA" "$URL" | tr -d '\r' | awk 'tolower($1)=="content-length:" {v=$2} END {print v}')"
[[ "$remote_size" == "$FULL_SIZE" ]] \
  || { echo "FATAL: remote size '$remote_size' != $FULL_SIZE" >&2; exit 1; }
echo "version pins OK: md5 $FULL_MD5, size $FULL_SIZE"

# ------------------------------------------------------------ prefix
if [[ -f "$OUT" ]]; then
  echo "prefix already present; re-validating"
  python3 -I "$RECIPE_DIR/scripts/check_prefix.py" "$OUT"
  date -Is > "$DOWNLOAD_DIR/COMPLETE"
  echo "[$(date -Is)] download done (existing prefix)"
  exit 0
fi
rm -f "$DOWNLOAD_DIR/COMPLETE"
touch "$PART"
for attempt in $(seq 1 60); do
  have=$(stat -c %s "$PART")
  (( have == PREFIX_BYTES )) && break
  (( have > PREFIX_BYTES )) && { echo "FATAL: .part larger than prefix ($have)" >&2; rm -f "$PART"; exit 1; }
  want=$(( PREFIX_BYTES - have ))
  echo "[$(date -Is)] attempt $attempt: bytes $have-$(( PREFIX_BYTES - 1 )) ($want to go)"
  rm -f "$PIECE"
  code="$(curl -fL --globoff --retry 10 --retry-delay 5 --retry-all-errors --connect-timeout 30 \
           --speed-limit 1024 --speed-time 120 --user-agent "$UA" --max-filesize "$want" \
           --range "$have-$(( PREFIX_BYTES - 1 ))" --output "$PIECE" --write-out '%{http_code}' \
           "$URL")" || echo "curl exited non-zero (http $code); keeping the partial piece if it is a 206 body"
  got=$(stat -c %s "$PIECE" 2>/dev/null || echo 0)
  if [[ "$code" != "206" ]]; then
    echo "http status '$code' is not 206; discarding $got bytes"
    rm -f "$PIECE"; sleep 10; continue
  fi
  (( got <= want )) || { echo "FATAL: oversized piece $got > $want" >&2; rm -f "$PIECE"; exit 1; }
  cat "$PIECE" >> "$PART"
  rm -f "$PIECE"
done
have=$(stat -c %s "$PART")
(( have == PREFIX_BYTES )) || { echo "FATAL: gave up at $have of $PREFIX_BYTES bytes (re-run to resume)" >&2; exit 1; }

if ! python3 -I "$RECIPE_DIR/scripts/check_prefix.py" "$PART"; then
  echo "FATAL: prefix failed validation; removing it" >&2
  rm -f "$PART"
  exit 1
fi
mv "$PART" "$OUT"
date -Is > "$DOWNLOAD_DIR/COMPLETE"
echo "[$(date -Is)] download done bytes=$PREFIX_BYTES"
