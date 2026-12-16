#!/usr/bin/env bash
# Fetch only the byte ranges of NREL NSRDB GOES/aggregated/v3.2.2/nsrdb_2010.h5
# (1.6 TB, public anonymous S3, never downloaded whole) that the recipe needs:
#   1. 64 KiB-aligned metadata blocks (superblock, root group, /cloud_type,
#      /meta and /time_index object headers, every node of the /cloud_type
#      version-1 chunk B-tree, about 21 MB in total);
#   2. the contiguous /time_index (438,000 B) and, for each selected site-chunk
#      column, its 1000 /meta rows (130,000 B per column, 25 columns);
#   3. the 225 selected /cloud_type chunks (25 site-chunk columns x 9 time
#      chunks, 2,000,000 B each), at addresses read from the B-tree leaves.
# scripts/nsrdb_ct.py walks the local range cache and names the next missing
# ranges (exit 10); curl fetches each range separately with retries,
# stall-based speed limits and an If-Match header pinned to the object's ETag;
# commit keeps only ranges whose byte length is exact. Validation: HEAD size +
# ETag, superblock EOF, /cloud_type dtype int8 / shape / chunking / no filter /
# scale factors = 1 / code-table units / physical range / data_source,
# B-tree root and leaf count (18,171), /meta compound layout, time_index span,
# the pinned sha256 of the resolved chunk list, every used byte a valid code
# in {-15, 0..12}, and the zero fill tail of the last time chunk.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="nrel_nsrdb_goes_v322_cloud_type_codes_i8"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
STORE="$DOWNLOAD_DIR/ranges"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
URL="https://nrel-pds-nsrdb.s3.amazonaws.com/GOES/aggregated/v3.2.2/nsrdb_2010.h5"
SIZE=1599024650686
ETAG='"2cd10cd923a20d7435752093a215a1e4-5957"'
CHUNK_LIST_SHA256="e04a8f80d9fbfaa0822fe3c4d3ec6f8c2f184edc1653689df758032b31f88d6a"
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
final = [b for b in blocks if " 200" in b["status"] and "content-length" in b][-1]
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
  python3 -I "$RECIPE_DIR/scripts/nsrdb_ct.py" need --store "$STORE" \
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
  python3 -I "$RECIPE_DIR/scripts/nsrdb_ct.py" commit --store "$STORE"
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
