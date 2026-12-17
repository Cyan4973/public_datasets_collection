#!/usr/bin/env bash
# Fetch the pinned attachments of data.transportation.gov view ixg2-6cni
# ("Seattle 20 Second Freeway", USDOT Data Capture & Management test data set):
#   - view metadata JSON (licence + attachment list evidence)
#   - CabinetsInfo_and_LoopsInfo.zip              29,347 bytes (sha256 pinned)
#   - 2011-10-11_to_2011-10-25.zip           813,243,060 bytes (15 daily CSV members)
#   - 2011-10-26_to_2011-10-31.zip           325,487,542 bytes ( 6 daily CSV members)
# Total about 1.14 GB. Big files go to .part with resumable curl (-C -, stall
# detection, no --max-time), then are validated before the rename: pinned size,
# pinned central directory (member names, Deflate64 method 9, sizes, CRC-32,
# offsets), local headers, and a full `unzip -tqq` CRC test. SHA-256 of every
# archive is written to SHA256SUMS and compared with the pin when one is set.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="usdot_dcm_seattle_wsdot_loop_20s_scan_count_u16"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
export PYTHONDONTWRITEBYTECODE=1
CHECK=(python3 -B -I "$RECIPE_DIR/scripts/dlcheck.py")
META_URL="https://data.transportation.gov/api/views/ixg2-6cni.json"

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

if ! unzip -v 2>/dev/null | grep -q USE_DEFLATE64; then
  echo "FATAL: Info-ZIP unzip with USE_DEFLATE64 is required (members are ZIP method 9)" >&2
  exit 1
fi

# 1. View metadata (licence evidence). Not hash-pinned: Socrata rewrites view statistics.
curl -fsSL --retry 5 --retry-delay 5 --max-time 120 -o "$DOWNLOAD_DIR/view_metadata.json.part" "$META_URL"
"${CHECK[@]}" meta "$DOWNLOAD_DIR/view_metadata.json.part"
mv "$DOWNLOAD_DIR/view_metadata.json.part" "$DOWNLOAD_DIR/view_metadata.json"

# 2. Archives.
: > "$DOWNLOAD_DIR/SHA256SUMS.part"
while IFS=$'\t' read -r key url fname size sha; do
  dest="$DOWNLOAD_DIR/$fname"
  if [[ -f "$dest" ]]; then
    "${CHECK[@]}" zip "$dest" "$key"
    echo "cached $fname"
  else
    part="$dest.part"
    have=0
    [[ -f "$part" ]] && have=$(stat -c %s "$part")
    if (( have > size )); then
      echo "discarding oversized partial $part ($have > $size)"
      rm -f "$part"; have=0
    fi
    if (( have < size )); then
      echo "[$(date -Is)] fetching $fname ($size bytes, resuming at $have)"
      curl -fL -C - --retry 10 --retry-delay 5 --retry-all-errors \
        --speed-limit 1024 --speed-time 120 -sS -o "$part" "$url" </dev/null
    fi
    "${CHECK[@]}" zip "$part" "$key"
    echo "[$(date -Is)] CRC-testing all members of $fname with unzip -tqq"
    if ! unzip -tqq "$part" </dev/null; then
      echo "FATAL: unzip CRC test failed for $part; delete it and re-run" >&2
      exit 1
    fi
    mv "$part" "$dest"
  fi
  got_sha=$(sha256sum "$dest" | awk '{print $1}')
  if [[ "$sha" != "-" && "$got_sha" != "$sha" ]]; then
    echo "FATAL: sha256 of $fname is $got_sha, pinned $sha" >&2
    exit 1
  fi
  printf '%s  %s\n' "$got_sha" "$fname" >> "$DOWNLOAD_DIR/SHA256SUMS.part"
  echo "ok $fname sha256=$got_sha"
done < <("${CHECK[@]}" keys)
mv "$DOWNLOAD_DIR/SHA256SUMS.part" "$DOWNLOAD_DIR/SHA256SUMS"

du -sb "$DOWNLOAD_DIR" | awk '{print "download bytes " $1}'
echo "[$(date -Is)] download done dataset=$DATASET_ID"
