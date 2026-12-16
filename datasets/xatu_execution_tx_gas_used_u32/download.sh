#!/usr/bin/env bash
# Footer-driven range projection of 130 pinned ethPandaOps Xatu mainnet 1000-block partitions
# (CC BY 4.0), post-Merge blocks 15,538,000 .. 26,400,999. For each partition C in partitions.tsv
# this fetches ONLY:
#   * canonical_execution_transaction/1000/C.parquet (23-65 MB, never fetched whole):
#       the 8-byte trailer, the ~2.5 KB footer, and the column chunks block_number,
#       transaction_index and gas_used of every row group (~0.4-0.9 MB per partition)
#   * canonical_execution_block/1000/C.parquet, whole (58-136 KB), for the completeness check
# Validation: HEAD content-length + ETag of the transaction object must equal the pins; the block
# file must have the pinned size and md5(body) == pinned ETag (single-part objects); every range
# response must be HTTP 206 with exactly the requested length; the footer must carry the expected
# REQUIRED UInt64 columns; and scripts/gasused.py check decodes every chunk and requires, per block,
# transaction_index = 0..n-1 without gaps, 21000 <= gas_used < 2^32, and
# block.gas_used == sum of its transactions' gas_used (a complete partition, pre-EIP-8037 accounting).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="xatu_execution_tx_gas_used_u32"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
BASE="https://data.ethpandaops.io/xatu/mainnet/databases/default"
UA="openzl-public-datasets-xatu-tx-gas/1.0"
PY=(python3 -I -B "$RECIPE_DIR/scripts/gasused.py")

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

python3 -I -B "$RECIPE_DIR/scripts/selftest_xatu_pq.py"

# range_get URL START LENGTH DEST : exact-length 206 response or failure (never a full file).
range_get() {
  local url="$1" start="$2" len="$3" dest="$4" end code got attempt
  end=$((start + len - 1))
  if [ -f "$dest" ] && [ "$(stat -c %s "$dest")" = "$len" ] && [ "${FORCE_DOWNLOAD:-0}" != "1" ]; then
    return 0
  fi
  rm -f "$dest" "$dest.part"
  for attempt in 1 2 3 4 5 6; do
    code="$(curl --silent --show-error --location --range "$start-$end" \
      --max-filesize $((len + 4096)) --speed-limit 1024 --speed-time 120 \
      --retry 5 --retry-delay 5 --retry-all-errors --user-agent "$UA" \
      --output "$dest.part" --write-out '%{http_code}' "$url" || true)"
    got="$(stat -c %s "$dest.part" 2>/dev/null || echo 0)"
    if [ "$code" = "206" ] && [ "$got" = "$len" ]; then
      mv "$dest.part" "$dest"
      return 0
    fi
    echo "range_get retry $attempt: $url bytes=$start-$end http=$code got=$got" >&2
    rm -f "$dest.part"
    sleep $((attempt * 5))
  done
  echo "ERROR: range GET failed: $url bytes=$start-$end" >&2
  return 1
}

# whole_get URL SIZE MD5 DEST : small single-part object, size + md5 must match the pin.
whole_get() {
  local url="$1" size="$2" md5="$3" dest="$4" code attempt
  if [ -f "$dest" ] && [ "$(stat -c %s "$dest")" = "$size" ] \
     && [ "$(md5sum "$dest" | cut -d' ' -f1)" = "$md5" ] && [ "${FORCE_DOWNLOAD:-0}" != "1" ]; then
    return 0
  fi
  rm -f "$dest" "$dest.part"
  for attempt in 1 2 3 4 5 6; do
    code="$(curl --silent --show-error --location --max-filesize $((size + 4096)) \
      --speed-limit 1024 --speed-time 120 --retry 5 --retry-delay 5 --retry-all-errors \
      --user-agent "$UA" --output "$dest.part" --write-out '%{http_code}' "$url" || true)"
    if [ "$code" = "200" ] && [ "$(stat -c %s "$dest.part" 2>/dev/null || echo 0)" = "$size" ] \
       && [ "$(md5sum "$dest.part" | cut -d' ' -f1)" = "$md5" ]; then
      mv "$dest.part" "$dest"
      return 0
    fi
    echo "whole_get retry $attempt: $url http=$code" >&2
    rm -f "$dest.part"
    sleep $((attempt * 5))
  done
  echo "ERROR: GET failed or object changed (size/md5 pin): $url" >&2
  return 1
}

total=0
nparts=0
while IFS=$'\t' read -r chunk tx_size tx_etag blk_size blk_etag tx_lastmod; do
  case "$chunk" in ''|'#'*) continue ;; esac
  tx_url="$BASE/canonical_execution_transaction/1000/$chunk.parquet"
  blk_url="$BASE/canonical_execution_block/1000/$chunk.parquet"
  dir="$DOWNLOAD_DIR/$chunk"
  mkdir -p "$dir"

  # 1. pin check of the transaction object (size + ETag)
  head="$(curl --silent --show-error --location --head --max-time 60 --retry 5 --retry-delay 5 \
    --retry-all-errors --user-agent "$UA" "$tx_url" | tr -d '\r')"
  r_size="$(awk -F': ' 'tolower($1)=="content-length"{v=$2} END{print v}' <<<"$head")"
  r_etag="$(awk -F': ' 'tolower($1)=="etag"{v=$2} END{print v}' <<<"$head" | tr -d '"')"
  if [ "$r_size" != "$tx_size" ] || [ "$r_etag" != "$tx_etag" ]; then
    echo "ERROR: partition $chunk transaction object changed: size=$r_size etag=$r_etag (pinned $tx_size $tx_etag)" >&2
    exit 1
  fi
  echo "$tx_size" > "$dir/tx_size.txt"

  # 2. footer: last 8 bytes -> metadata length -> exact footer range
  range_get "$tx_url" $((tx_size - 8)) 8 "$dir/tx_tail8.bin"
  meta_len="$("${PY[@]}" footer-len "$dir/tx_tail8.bin")"
  if [ "$meta_len" -le 0 ] || [ "$meta_len" -gt 4000000 ]; then
    echo "ERROR: partition $chunk implausible footer length $meta_len" >&2
    exit 1
  fi
  flen=$((meta_len + 8))
  range_get "$tx_url" $((tx_size - flen)) "$flen" "$dir/tx_footer.bin"

  # 3. plan the column chunks from the footer and fetch them
  "${PY[@]}" plan "$dir/tx_footer.bin" "$tx_size" "$chunk" > "$dir/plan.tsv"
  part_bytes=$((flen + 8))
  while IFS=$'\t' read -r rg col start len; do
    range_get "$tx_url" "$start" "$len" "$dir/rg$rg.$col.bin"
    part_bytes=$((part_bytes + len))
  done < "$dir/plan.tsv"

  # 4. the whole block file (completeness reference)
  whole_get "$blk_url" "$blk_size" "$blk_etag" "$dir/block.parquet"
  part_bytes=$((part_bytes + blk_size))

  # 5. semantic validation
  "${PY[@]}" check "$dir" "$chunk"
  total=$((total + part_bytes))
  nparts=$((nparts + 1))
done < "$RECIPE_DIR/partitions.tsv"

echo "[$(date -Is)] download done dataset=$DATASET_ID partitions=$nparts fetched_bytes=$total"
