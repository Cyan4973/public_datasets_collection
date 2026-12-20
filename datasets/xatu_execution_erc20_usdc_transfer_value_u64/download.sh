#!/usr/bin/env bash
# Footer-driven range projection of 302 pinned ethPandaOps Xatu mainnet 1000-block partitions of
# canonical_execution_erc20_transfers (CC BY 4.0), chunks 11,000,000 .. 26,400,000 (one every
# 50,000 blocks; see partitions.tsv / discover.sh). For each partition C this fetches ONLY:
#   the 8-byte trailer, the ~1.6 KB footer, and the column chunks updated_date_time, block_number,
#   log_index, erc20 and value of every row group (~0.6-3 MB per partition; the files are 4-22 MB
#   and are never fetched whole; addresses and transaction hashes are never downloaded).
# Validation: HEAD content-length + ETag must equal the pins; every range response must be HTTP 206
# with exactly the requested length; the footer must carry the expected REQUIRED columns and its
# block_number statistics must span exactly C..C+999; scripts/usdc.py check decodes every chunk,
# de-duplicates on (block_number, log_index), and requires every kept USDC value to fit uint64.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="xatu_execution_erc20_usdc_transfer_value_u64"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
BASE="https://data.ethpandaops.io/xatu/mainnet/databases/default/canonical_execution_erc20_transfers/1000"
UA="openzl-public-datasets-xatu-usdc/1.0"
PY=(python3 -I -B "$RECIPE_DIR/scripts/usdc.py")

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

total=0
nparts=0
while IFS=$'\t' read -r chunk size etag lastmod; do
  case "$chunk" in ''|'#'*) continue ;; esac
  url="$BASE/$chunk.parquet"
  dir="$DOWNLOAD_DIR/$chunk"
  mkdir -p "$dir"

  # 1. pin check (size + ETag)
  head="$(curl --silent --show-error --location --head --max-time 60 --retry 5 --retry-delay 5 \
    --retry-all-errors --user-agent "$UA" "$url" | tr -d '\r')"
  r_size="$(awk -F': ' 'tolower($1)=="content-length"{v=$2} END{print v}' <<<"$head")"
  r_etag="$(awk -F': ' 'tolower($1)=="etag"{v=$2} END{print v}' <<<"$head" | tr -d '"')"
  if [ "$r_size" != "$size" ] || [ "$r_etag" != "$etag" ]; then
    echo "ERROR: partition $chunk object changed: size=$r_size etag=$r_etag (pinned $size $etag)" >&2
    exit 1
  fi
  echo "$size" > "$dir/size.txt"

  # 2. footer: last 8 bytes -> metadata length -> exact footer range
  range_get "$url" $((size - 8)) 8 "$dir/tail8.bin"
  meta_len="$("${PY[@]}" footer-len "$dir/tail8.bin")"
  if [ "$meta_len" -le 0 ] || [ "$meta_len" -gt 4000000 ]; then
    echo "ERROR: partition $chunk implausible footer length $meta_len" >&2
    exit 1
  fi
  flen=$((meta_len + 8))
  range_get "$url" $((size - flen)) "$flen" "$dir/footer.bin"

  # 3. plan the column chunks from the footer and fetch them
  "${PY[@]}" plan "$dir/footer.bin" "$size" "$chunk" > "$dir/plan.tsv"
  part_bytes=$((flen + 8))
  while IFS=$'\t' read -r rg col start len; do
    range_get "$url" "$start" "$len" "$dir/rg$rg.$col.bin"
    part_bytes=$((part_bytes + len))
  done < "$dir/plan.tsv"

  # 4. semantic validation (decode, de-duplicate, USDC filter, uint64 range)
  "${PY[@]}" check "$dir" "$chunk"
  total=$((total + part_bytes))
  nparts=$((nparts + 1))
done < "$RECIPE_DIR/partitions.tsv"

echo "[$(date -Is)] download done dataset=$DATASET_ID partitions=$nparts fetched_bytes=$total"
