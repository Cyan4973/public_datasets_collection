#!/usr/bin/env bash
# Fetch only the byte ranges needed from the 664 GB public WIND Toolkit file
# s3://nrel-pds-wtk/vietnam/wtk_vietnam_2016.h5: HDF5 metadata (superblock,
# object headers, the /windspeed_100m chunk B-tree nodes on the path to the
# wanted chunks only, the 5-leaf /coordinates B-tree, coordinate slices of
# the selected sites, /time_index) in 4 KiB-aligned blocks, then 224 selected
# /windspeed_100m chunks of exactly 1,999,872 bytes each (about 450 MB total).
# No open-ended GET is ever sent: every request is an explicit closed byte
# range with If-Match pinned to the object's ETag, and commit keeps only
# ranges whose byte length is exact. Validation: HEAD size + ETag, superblock
# EOF, /windspeed_100m dtype (uint16 LE) / shape / chunking / no filters /
# scale_factor=100 / fill_value=65535 / units, pinned B-tree roots, time_index
# span, zero fill tail of the last time chunk, and the pinned sha256 of the
# resolved chunk list. Re-runs resume from the range cache.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="nrel_wtk_vietnam_2016_hourly_windspeed_100m_u16"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
STORE="$DOWNLOAD_DIR/ranges"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
URL="https://nrel-pds-wtk.s3.amazonaws.com/vietnam/wtk_vietnam_2016.h5"
SIZE=664086414728
ETAG='"2478e337871215af2e7ad57fc433144a-9896"'
CHUNK_LIST_SHA256="${CHUNK_LIST_SHA256:-3c653ce01b71f338774a1523a639340cc2dc733e18b7935644e3372ce43cbf2d}"
MAX_ROUNDS=40
MAX_STALLED=6

mkdir -p "$STORE" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

# Self-test the HDF5 range reader and extraction on synthetic files first.
SELFTEST_DIR="$(mktemp -d)"
trap 'rm -rf "$SELFTEST_DIR"' EXIT
python3 -I "$RECIPE_DIR/scripts/selftest.py" "$SELFTEST_DIR"

# Pin the remote object: size and ETag must match.
curl -fsSIL --retry 5 --retry-delay 5 --max-time 120 -D "$DOWNLOAD_DIR/head.txt" -o /dev/null "$URL"
python3 -I - "$DOWNLOAD_DIR/head.txt" "$SIZE" "$ETAG" <<'PY'
import sys
lines = open(sys.argv[1], encoding="latin-1").read().replace("\r", "").split("\n")
blocks, cur = [], {}
for ln in lines:
    if ln.startswith("HTTP/"):
        cur = {"status": ln}
        blocks.append(cur)
    elif ":" in ln:
        k, v = ln.split(":", 1)
        cur[k.strip().lower()] = v.strip()
final = [b for b in blocks if " 200" in b["status"] and "etag" in b][-1]
size, etag = final.get("content-length"), final.get("etag")
if size != sys.argv[2] or etag != sys.argv[3]:
    sys.exit(f"remote object changed: size={size} etag={etag}")
print(f"head ok size={size} etag={etag}")
PY

stalled=0
prev_bytes=-1
done_ok=0
for round in $(seq 1 "$MAX_ROUNDS"); do
  set +e
  python3 -I "$RECIPE_DIR/scripts/wtk_ws.py" need --store "$STORE" \
    --config "$DOWNLOAD_DIR/curl_round.cfg" --plan "$DOWNLOAD_DIR/plan.json" \
    --chunk-list-sha256 "$CHUNK_LIST_SHA256"
  rc=$?
  set -e
  if [[ $rc -eq 0 ]]; then
    done_ok=1
    break
  elif [[ $rc -ne 10 ]]; then
    echo "planner failed rc=$rc" >&2
    exit 1
  fi
  set +e
  curl --parallel --parallel-max 6 -K "$DOWNLOAD_DIR/curl_round.cfg"
  crc=$?
  set -e
  python3 -I "$RECIPE_DIR/scripts/wtk_ws.py" commit --store "$STORE"
  have=$(du -sb "$STORE" | cut -f1)
  echo "  round $round curl_rc=$crc cached_bytes=$have"
  if [[ "$have" -le "$prev_bytes" ]]; then
    stalled=$((stalled + 1))
    if [[ $stalled -ge $MAX_STALLED ]]; then
      echo "no progress for $MAX_STALLED rounds" >&2
      exit 1
    fi
    sleep $((10 * stalled))
  else
    stalled=0
  fi
  prev_bytes=$have
done
if [[ $done_ok -ne 1 ]]; then
  echo "exceeded $MAX_ROUNDS rounds" >&2
  exit 1
fi
rm -f "$DOWNLOAD_DIR/curl_round.cfg"
echo "[$(date -Is)] download done dataset=$DATASET_ID range_files=$(ls "$STORE" | wc -l) bytes=$(du -sb "$STORE" | cut -f1)"
