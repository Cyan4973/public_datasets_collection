#!/usr/bin/env bash
# Author-phase discovery (documents how days.tsv was produced; not part of download/build).
# For every UTC day of 2024, range-GET the last 16 KiB of
#   https://data.ethpandaops.io/xatu/mainnet/databases/default/canonical_beacon_block_withdrawal/YYYY/M/D.parquet
# (non-zero-padded path; zero-padded paths return 404), record the object size (Content-Range total),
# ETag (= MD5 of the whole object) and Last-Modified, parse the parquet footer and pin num_rows,
# row-group count, footer length and the slot / withdrawal_index min/max statistics into days.tsv.
# About 6 MB of tails in total, one sequential curl process.
#   DATA_DIR=/tmp/somewhere bash discover.sh   # writes $RECIPE_DIR/days.tsv
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="xatu_beacon_withdrawal_amount_gwei_u64"
OUT="$DATA_ROOT/downloads/$DATASET_ID/discover"
BASE_URL="https://data.ethpandaops.io/xatu/mainnet/databases/default/canonical_beacon_block_withdrawal"
UA="openzl-public-datasets-xatu-withdrawals/1.0"
TAIL_BYTES=16384
PY=(python3 -I -B "$RECIPE_DIR/scripts/withdrawals.py")

mkdir -p "$OUT"
cfg="$OUT/tails.curlrc"
: > "$cfg"
first=1
while IFS=$'\t' read -r day path; do
  [ -s "$OUT/$day.tail" ] && [ -s "$OUT/$day.hdr" ] && continue
  [ "$first" = 1 ] || echo "next" >> "$cfg"
  first=0
  cat >> "$cfg" <<EOF
url = "$BASE_URL/$path.parquet"
output = "$OUT/$day.tail"
dump-header = "$OUT/$day.hdr"
range = "-$TAIL_BYTES"
user-agent = "$UA"
silent
show-error
fail
location
max-time = 120
retry = 4
retry-delay = 5
retry-all-errors
EOF
done < <("${PY[@]}" days)
if [ -s "$cfg" ]; then
  curl --config "$cfg"
fi
"${PY[@]}" pin --tails "$OUT" --out "$RECIPE_DIR/days.tsv"
