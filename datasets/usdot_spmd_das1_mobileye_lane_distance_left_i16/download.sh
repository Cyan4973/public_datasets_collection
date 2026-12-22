#!/usr/bin/env bash
# Fetch only the SPMD DAS1 DataLane member (plus the licence member and the
# ZIP64 central directory) out of the 117 GB SPMD.zip on data.transportation.gov
# (view deww-aa3r, blob 9a19fca6-465a-4247-ad4c-28c67cf7ef8b) with explicit
# HTTP byte ranges:
#   1. liveness + archive size  (one-byte range GET, -L)
#   2. central directory tail   [117346011940 .. end], 5,021 bytes; re-parsed
#      and required to match every pin in scripts/pins.py
#   3. licence member           SPMD/copyright_and_version document.zip, 1,183 bytes;
#      the DAS1 'CC BY-SA 3.0 Unported' block is required
#   4. DataLane member          SPMD/DataLane.csv.zip local header + data +
#      16-byte data descriptor = 468,776,014 bytes, then both deflate layers
#      are stream-inflated (nothing written) and outer CRC32 0xf6c62834 /
#      543,415,057 B and inner DataLane.csv CRC32 0xa474e248 / 4,067,271,933 B
#      are checked.
# NOTE: curl's -C - must NOT be combined with -r: curl 7.76 then sends
# 'Range: bytes=<have>-' against the whole 117 GB object. Resume is done here
# by hand: each attempt requests the explicit remaining range
# [first+have .. last] into a chunk file, which is appended only when the
# response is 206 with exactly that Content-Range.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="usdot_spmd_das1_mobileye_lane_distance_left_i16"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
export PYTHONDONTWRITEBYTECODE=1
PY=(python3 -B -I)
CHECK=("${PY[@]}" "$RECIPE_DIR/scripts/dlcheck.py")
pin() { "${PY[@]}" -c "import sys; sys.path.insert(0, sys.argv[1]); import pins; print(getattr(pins, sys.argv[2]))" "$RECIPE_DIR/scripts" "$1"; }

URL="$(pin URL)"
ARCHIVE_SIZE="$(pin ARCHIVE_SIZE)"
TAIL_FIRST="$(pin TAIL_FIRST)"; TAIL_LAST="$(pin TAIL_LAST)"
LIC_FIRST="$(pin LIC_FIRST)";   LIC_LAST="$(pin LIC_LAST)";   LIC_FILE="$(pin LIC_FILE)"
LANE_FIRST="$(pin LANE_FIRST)"; LANE_LAST="$(pin LANE_LAST)"; LANE_FILE="$(pin LANE_FILE)"

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

# fetch_range FIRST LAST DEST : resumable explicit-range fetch into DEST.part.
fetch_range() {
  local first="$1" last="$2" dest="$3"
  local total=$((last - first + 1)) part="$dest.part" chunk="$dest.chunk" hdr="$dest.hdr"
  local attempt have start code rc
  for attempt in $(seq 1 40); do
    have=0
    [[ -f "$part" ]] && have=$(stat -c %s "$part")
    if (( have == total )); then break; fi
    if (( have > total )); then echo "oversized $part, restarting"; rm -f "$part"; continue; fi
    start=$((first + have))
    echo "[$(date -Is)] $(basename "$dest"): bytes $start-$last ($((total - have)) remaining, attempt $attempt)"
    rm -f "$chunk" "$hdr"
    set +e
    code=$(curl -sS -L --connect-timeout 60 --speed-limit 1024 --speed-time 120 \
      -r "$start-$last" -D "$hdr" -o "$chunk" -w '%{http_code}' "$URL" </dev/null)
    rc=$?
    set -e
    if [[ "$code" == "206" ]] && grep -qi "^content-range: bytes $start-$last/$ARCHIVE_SIZE" "$hdr" && [[ -f "$chunk" ]]; then
      cat "$chunk" >> "$part"
    else
      echo "  rejected response: http=$code curl_rc=$rc content-range=$(grep -i '^content-range' "$hdr" 2>/dev/null | tail -1 | tr -d '\r')"
    fi
    rm -f "$chunk" "$hdr"
    have=$(stat -c %s "$part" 2>/dev/null || echo 0)
    if (( have != total )); then sleep $(( attempt < 6 ? attempt * 5 : 30 )); fi
  done
  have=$(stat -c %s "$part" 2>/dev/null || echo 0)
  if (( have != total )); then echo "FATAL: $(basename "$dest") incomplete ($have/$total bytes)" >&2; return 1; fi
  mv "$part" "$dest"
}

# 1. Liveness and archive identity.
hdr="$(curl -sS -L --max-time 120 --retry 5 --retry-delay 10 -r 0-0 -D - -o /dev/null "$URL")"
total_seen="$(printf '%s\n' "$hdr" | tr -d '\r' | grep -i '^content-range:' | tail -1 | sed 's#.*/##')"
if [[ "$total_seen" != "$ARCHIVE_SIZE" ]]; then
  echo "FATAL: SPMD.zip size '$total_seen' != pinned $ARCHIVE_SIZE (archive changed?)" >&2
  exit 1
fi
echo "SPMD.zip live, $ARCHIVE_SIZE bytes"

# 2. Central directory (always re-fetched and re-checked).
rm -f "$DOWNLOAD_DIR/zip64_tail.bin"
fetch_range "$TAIL_FIRST" "$TAIL_LAST" "$DOWNLOAD_DIR/zip64_tail.bin"
"${CHECK[@]}" cd "$DOWNLOAD_DIR/zip64_tail.bin"

# 3. Licence member.
rm -f "$DOWNLOAD_DIR/$LIC_FILE"
fetch_range "$LIC_FIRST" "$LIC_LAST" "$DOWNLOAD_DIR/$LIC_FILE"
"${CHECK[@]}" license "$DOWNLOAD_DIR/$LIC_FILE" "$DOWNLOAD_DIR/license_and_copyright.txt"

# 4. DataLane member (resumable; validated by full double inflate + CRC32).
# A member rejected by an earlier run is re-validated (full double inflate +
# CRC32) instead of re-fetched; it is deleted and re-fetched if still invalid.
if [[ -f "$DOWNLOAD_DIR/$LANE_FILE.invalid" && ! -f "$DOWNLOAD_DIR/$LANE_FILE" ]]; then
  mv "$DOWNLOAD_DIR/$LANE_FILE.invalid" "$DOWNLOAD_DIR/$LANE_FILE"
fi
rm -f "$DOWNLOAD_DIR/$LANE_FILE.invalid"
if [[ -f "$DOWNLOAD_DIR/$LANE_FILE" ]] && "${CHECK[@]}" member "$DOWNLOAD_DIR/$LANE_FILE"; then
  echo "cached $LANE_FILE (valid)"
else
  if [[ -f "$DOWNLOAD_DIR/$LANE_FILE" ]]; then
    echo "existing $LANE_FILE invalid; re-fetching"
    rm -f "$DOWNLOAD_DIR/$LANE_FILE"
  fi
  fetch_range "$LANE_FIRST" "$LANE_LAST" "$DOWNLOAD_DIR/$LANE_FILE"
  if ! "${CHECK[@]}" member "$DOWNLOAD_DIR/$LANE_FILE"; then
    mv "$DOWNLOAD_DIR/$LANE_FILE" "$DOWNLOAD_DIR/$LANE_FILE.invalid"
    echo "FATAL: DataLane member failed validation (kept as .invalid for inspection)" >&2
    exit 1
  fi
fi

( cd "$DOWNLOAD_DIR" && sha256sum zip64_tail.bin "$LIC_FILE" "$LANE_FILE" license_and_copyright.txt > SHA256SUMS )
cat "$DOWNLOAD_DIR/SHA256SUMS"
du -sb "$DOWNLOAD_DIR" | awk '{print "download bytes " $1}'
echo "[$(date -Is)] download done dataset=$DATASET_ID"
