#!/usr/bin/env bash
# Download the imagesTr part of Mendeley Data pwh8tph424 version 3 (FNTD
# neutron-dosimetry images, CC BY 4.0) as two byte ranges of the bulk zip:
#   * bytes [0, 494510150)            -> all 1,800 imagesTr PNG members (contiguous)
#   * bytes [1079689714, 1080829436)  -> central directory + EOCD (sha256 pinned)
# plus the dataset metadata JSON (licence evidence). The per-file Mendeley
# endpoint answers a Cloudflare 403 to curl, so only the bulk zip endpoint is
# used. It answers 302 to a presigned S3 URL that expires after 300 s, so every
# chunk request goes back to the API URL and re-resolves the redirect.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="mendeley_fntd_neutron_dosimetry_track_images_u16"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
export PYTHONDONTWRITEBYTECODE=1

ZIP_URL="https://data.mendeley.com/public-api/zip/pwh8tph424/download/3"
META_URL="https://data.mendeley.com/public-api/datasets/pwh8tph424?version=3"
ZIP_SIZE=1080829436
PREFIX_LEN=494510150
CD_OFFSET=1079689714
CHUNK=$((32 * 1024 * 1024))
MAX_TRIES="${MAX_TRIES:-10}"
UA="openzl-public-datasets-fntd/1.0"
CHECK="$RECIPE_DIR/scripts/fntd_download_check.py"
TAIL="$DOWNLOAD_DIR/pwh8tph424-3.cd_tail.bin"
PREFIX="$DOWNLOAD_DIR/pwh8tph424-3.imagesTr_prefix.bin"

echo "[$(date -Is)] download start dataset=$DATASET_ID"
size_of() { stat -L -c %s "$1"; }

# 1. Dataset metadata (identity, DOI, licence). Small; refetched every run.
curl --fail --silent --show-error --location --retry 5 --retry-delay 3 --retry-all-errors \
  --max-time 120 --max-filesize 5000000 --user-agent "$UA" \
  --output "$DOWNLOAD_DIR/dataset_v3.json.part" "$META_URL"
mv "$DOWNLOAD_DIR/dataset_v3.json.part" "$DOWNLOAD_DIR/dataset_v3.json"
python3 -I -B "$CHECK" meta "$DOWNLOAD_DIR/dataset_v3.json"

# fetch_range START END OUT: one ranged GET through the API redirect; accepts
# only a 206 whose Content-Range is exactly START-END of the pinned zip size.
fetch_range() {
  local start="$1" end="$2" out="$3" want code cr try=1
  want=$((end - start + 1))
  while :; do
    rm -f "$out" "$out.hdr"
    code="$(curl --silent --show-error --location --globoff \
        --connect-timeout 30 --speed-limit 1024 --speed-time 120 \
        --user-agent "$UA" --range "$start-$end" \
        --dump-header "$out.hdr" --output "$out" --write-out '%{http_code}' \
        "$ZIP_URL" || true)"
    cr="$(grep -i '^content-range:' "$out.hdr" 2>/dev/null | tail -1 | tr -d '\r' | sed 's/^[^:]*: *//' || true)"
    if [ "$code" = "206" ] && [ "$cr" = "bytes $start-$end/$ZIP_SIZE" ] && [ -f "$out" ] && [ "$(size_of "$out")" = "$want" ]; then
      rm -f "$out.hdr"
      return 0
    fi
    echo "  range $start-$end attempt $try failed: http=$code content-range='$cr' bytes=$( [ -f "$out" ] && size_of "$out" || echo 0)"
    if [ "$try" -ge "$MAX_TRIES" ]; then
      rm -f "$out" "$out.hdr"
      echo "FATAL: giving up on range $start-$end after $try attempts (re-run to resume)" >&2
      return 1
    fi
    try=$((try + 1))
    sleep $((try * 5))
  done
}

# 2. Central directory + EOCD tail (sha256 pinned in scripts/fntd_pins.py).
if [ -f "$TAIL" ] && python3 -I -B "$CHECK" tail "$TAIL" >/dev/null 2>&1; then
  echo "cache_hit file=$(basename "$TAIL")"
else
  fetch_range "$CD_OFFSET" "$((ZIP_SIZE - 1))" "$TAIL.part"
  mv "$TAIL.part" "$TAIL"
fi
python3 -I -B "$CHECK" tail "$TAIL"

# 3. imagesTr prefix, appended chunk by chunk (resumable at chunk granularity).
if [ -f "$PREFIX" ] && [ "$(size_of "$PREFIX")" = "$PREFIX_LEN" ]; then
  echo "cache_hit file=$(basename "$PREFIX")"
else
  part="$PREFIX.part"
  touch "$part"
  have="$(size_of "$part")"
  if [ "$have" -gt "$PREFIX_LEN" ]; then
    echo "discarding oversized partial"; : > "$part"; have=0
  fi
  [ "$have" -gt 0 ] && echo "resuming prefix at byte $have"
  while [ "$have" -lt "$PREFIX_LEN" ]; do
    end=$((have + CHUNK - 1))
    [ "$end" -ge "$PREFIX_LEN" ] && end=$((PREFIX_LEN - 1))
    fetch_range "$have" "$end" "$DOWNLOAD_DIR/chunk.tmp"
    cat "$DOWNLOAD_DIR/chunk.tmp" >> "$part"
    rm -f "$DOWNLOAD_DIR/chunk.tmp"
    have="$(size_of "$part")"
    if [ "$have" != "$((end + 1))" ]; then
      echo "FATAL: prefix size $have after appending chunk ending at $end" >&2
      exit 1
    fi
    echo "  prefix bytes=$have/$PREFIX_LEN"
  done
  # Semantic check before the rename: every imagesTr member inflates to its
  # central-directory size and CRC32 and is a 504x504 16-bit grey PNG.
  if ! python3 -I -B "$CHECK" prefix "$TAIL" "$part"; then
    echo "FATAL: prefix failed validation; removing it" >&2
    rm -f "$part"
    exit 1
  fi
  mv "$part" "$PREFIX"
fi
python3 -I -B "$CHECK" prefix "$TAIL" "$PREFIX"

echo "[$(date -Is)] download done dataset=$DATASET_ID prefix_bytes=$(size_of "$PREFIX") tail_bytes=$(size_of "$TAIL")"
