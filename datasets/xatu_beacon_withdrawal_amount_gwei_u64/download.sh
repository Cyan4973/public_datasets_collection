#!/usr/bin/env bash
# Download the withdrawal columns of the 366 daily 2024 files of the ethPandaOps Xatu mainnet table
# canonical_beacon_block_withdrawal (CC BY 4.0) by footer-driven HTTP range projection:
#   https://data.ethpandaops.io/xatu/mainnet/databases/default/canonical_beacon_block_withdrawal/2024/M/D.parquet
# Only three column chunks per row group are fetched: slot (~34 KB), withdrawal_index (~550 KB; needed
# to restore sweep order, rows are shuffled inside each block) and withdrawal_amount (~510 KB). The other
# columns (block_root, validator index, address, client metadata) are never fetched. Expected total
# about 400 MB (vs 818 MB for the whole objects).
#
# Pins (days.tsv, from discover.sh): object size, ETag (MD5 of the whole object), footer length,
# num_rows, row-group count and slot / withdrawal_index footer statistics of every day.
# Per response checks: HTTP 206, Content-Range == requested range / pinned object size, ETag == pinned
# ETag (an upstream re-export is a hard error, not silently mixed), body length == range length.
# Per day semantic check (scripts/withdrawals.py accept-days): footer equals the pins, all three chunks
# decode completely (Thrift page headers, ZSTD, dictionary/RLE/PLAIN pages, exact value counts, no
# trailing bytes), decoded withdrawal_amount bytes reproduce the footer min/max statistics, every
# UInt128 amount has zero high 8 bytes and is > 0, every slot lies in the UTC day, withdrawal_index is
# strictly increasing along (slot, index) order, <= 16 withdrawals per block. A rejected day's chunks
# are deleted and refetched on the next pass (up to 6 passes).
# Resumable/idempotent: accepted footers (<day>.footer), chunks and days (<day>.ok) are kept.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="xatu_beacon_withdrawal_amount_gwei_u64"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
DAYS_DIR="$DOWNLOAD_DIR/days"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
BASE_URL="https://data.ethpandaops.io/xatu/mainnet/databases/default/canonical_beacon_block_withdrawal"
UA="openzl-public-datasets-xatu-withdrawals/1.0"
BATCH_ENTRIES=150
PASSES=6
PY=(python3 -I -B "$RECIPE_DIR/scripts/withdrawals.py")
ARGS=(--recipe-dir "$RECIPE_DIR" --dl "$DAYS_DIR")

mkdir -p "$DAYS_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

python3 -I -B "$RECIPE_DIR/scripts/selftest_xatu_pq.py"

# Liveness: one-byte range GET of the 2024-06-01 object.
code="$(curl --silent --show-error --location --range 0-0 --max-time 60 --retry 5 --retry-delay 5 \
  --retry-all-errors --user-agent "$UA" --output /dev/null --write-out '%{http_code}' \
  "$BASE_URL/2024/6/1.parquet" || true)"
if [ "$code" != "206" ]; then
  echo "ERROR: source not reachable or range requests unsupported (HTTP $code)" >&2
  exit 1
fi

cfg="$DOWNLOAD_DIR/batch.curlrc"
run_batches() {  # $1 = tail-ranges | chunk-ranges, $2 = accept-tails | accept-days
  while :; do
    "${PY[@]}" "$1" "${ARGS[@]}" --ua "$UA" --limit "$BATCH_ENTRIES" > "$cfg"
    [ -s "$cfg" ] || break
    n="$(grep -c '^url = ' "$cfg")"
    curl --config "$cfg" || echo "curl exit $? on a batch of $n requests (per-response validation decides)"
    "${PY[@]}" "$2" "${ARGS[@]}"
    echo "[$(date -Is)] $1: batch of $n requests done"
    # stop this pass if a batch made no progress at all (retried on the next pass)
    "${PY[@]}" "$1" "${ARGS[@]}" --ua "$UA" --limit "$BATCH_ENTRIES" | cmp -s - "$cfg" && break
    sleep 1
  done
}

pass=0
while :; do
  missing="$("${PY[@]}" missing "${ARGS[@]}")"
  [ "$missing" = "0" ] && break
  pass=$((pass + 1))
  if [ "$pass" -gt "$PASSES" ]; then
    echo "ERROR: $missing days still not accepted after $PASSES passes" >&2
    exit 1
  fi
  echo "[$(date -Is)] pass $pass: $missing days to fetch"
  [ "$pass" -gt 1 ] && sleep $((pass * 20))
  run_batches tail-ranges accept-tails
  run_batches chunk-ranges accept-days
done
rm -f "$cfg"

"${PY[@]}" finalize "${ARGS[@]}" --out "$DOWNLOAD_DIR/days_realized.tsv"
echo "[$(date -Is)] download done dataset=$DATASET_ID"
