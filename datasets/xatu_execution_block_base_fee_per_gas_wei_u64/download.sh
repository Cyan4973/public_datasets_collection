#!/usr/bin/env bash
# Download the ethPandaOps Xatu mainnet canonical_execution_block parquet chunks (CC BY 4.0)
# that cover Ethereum blocks 12,965,000 (London fork, 2021-08-05) .. 18,908,894 (last block of
# 2023-12, UTC): 5,944 whole 1000-block chunks of about 55-70 KB each (about 370 MB in total).
#
# Resumable and idempotent: a chunk is fetched only if <C>.parquet + <C>.sum are not already
# present with a matching size. Chunks are fetched in batches of 200 by ONE sequential curl
# process (a single kept-alive HTTP/2 connection, no parallelism), with a pause between batches.
# Validation of every chunk before it is accepted (scripts/basefee.py accept):
#   * final HTTP status 200 and body size == Content-Length
#   * ETag must be a single-part MD5 and equal md5(body) (the bucket's own per-object checksum)
#   * spot pins (size + MD5 recorded in the author phase) for chunks 12965000, 15000000, 18908000:
#     a mismatch means upstream re-exported the data and is a hard error
#   * full semantic decode: PAR1 magic, expected 11-column schema, one row group of 1000 rows,
#     block_number exactly C..C+999, strictly increasing block_date_time inside 2021-08-05..2024-01-02,
#     base_fee_per_gas non-null (OPTIONAL column, definition levels decoded) in [8, 2^63), and
#     consecutive base fees within the EIP-1559 1/8 step bound (+ integer slack); block 12965000 must carry 1 gwei.
# Rejected chunks are deleted and retried on the next pass (up to 8 passes).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="xatu_execution_block_base_fee_per_gas_wei_u64"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
CHUNKS_DIR="$DOWNLOAD_DIR/chunks"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
BASE_URL="https://data.ethpandaops.io/xatu/mainnet/databases/default/canonical_execution_block/1000"
UA="openzl-public-datasets-xatu-basefee/1.0"
BATCH=200
PASSES=8
PY=(python3 -I -B "$RECIPE_DIR/scripts/basefee.py")

mkdir -p "$CHUNKS_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

python3 -I -B "$RECIPE_DIR/scripts/selftest_xatu_pq.py"

# Liveness: one-byte range GET of the London chunk.
code="$(curl --silent --show-error --location --range 0-0 --max-time 60 --retry 5 --retry-delay 5 \
  --retry-all-errors --user-agent "$UA" --output /dev/null --write-out '%{http_code}' \
  "$BASE_URL/12965000.parquet" || true)"
if [ "$code" != "206" ] && [ "$code" != "200" ]; then
  echo "ERROR: source not reachable (HTTP $code)" >&2
  exit 1
fi

n_window="$("${PY[@]}" chunks --recipe-dir "$RECIPE_DIR" | wc -l)"
echo "window chunks: $n_window"

pass=0
while :; do
  mapfile -t missing < <("${PY[@]}" missing --recipe-dir "$RECIPE_DIR" --chunks-dir "$CHUNKS_DIR")
  if [ "${#missing[@]}" -eq 0 ]; then
    break
  fi
  pass=$((pass + 1))
  if [ "$pass" -gt "$PASSES" ]; then
    echo "ERROR: ${#missing[@]} chunks still missing after $PASSES passes (first: ${missing[0]})" >&2
    exit 1
  fi
  echo "[$(date -Is)] pass $pass: ${#missing[@]} chunks to fetch"
  [ "$pass" -gt 1 ] && sleep $((pass * 15))
  for ((i = 0; i < ${#missing[@]}; i += BATCH)); do
    batch=("${missing[@]:i:BATCH}")
    cfg="$DOWNLOAD_DIR/batch.curlrc"
    : > "$cfg"
    first=1
    for c in "${batch[@]}"; do
      rm -f "$CHUNKS_DIR/$c.parquet.part" "$CHUNKS_DIR/$c.hdr"
      [ "$first" = 1 ] || echo "next" >> "$cfg"
      first=0
      cat >> "$cfg" <<EOF
url = "$BASE_URL/$c.parquet"
output = "$CHUNKS_DIR/$c.parquet.part"
dump-header = "$CHUNKS_DIR/$c.hdr"
user-agent = "$UA"
silent
show-error
fail
location
max-filesize = 4000000
max-time = 300
speed-limit = 1024
speed-time = 60
retry = 4
retry-delay = 5
retry-all-errors
EOF
    done
    curl --config "$cfg" || echo "curl exit $? for batch starting ${batch[0]} (per-chunk validation decides)"
    "${PY[@]}" accept --chunks-dir "$CHUNKS_DIR" "${batch[@]}"
    rm -f "$CHUNKS_DIR"/*.hdr
    echo "[$(date -Is)] batch ${batch[0]}..${batch[-1]} done"
    sleep 1
  done
done
rm -f "$DOWNLOAD_DIR/batch.curlrc"

"${PY[@]}" finalize --recipe-dir "$RECIPE_DIR" --chunks-dir "$CHUNKS_DIR" --out "$DOWNLOAD_DIR/chunks.tsv"
echo "[$(date -Is)] download done dataset=$DATASET_ID"
