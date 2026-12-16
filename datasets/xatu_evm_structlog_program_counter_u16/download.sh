#!/usr/bin/env bash
# Footer-driven range projection of 30 pinned ethPandaOps Xatu mainnet structlog chunks (CC BY 4.0).
# For each chunk C in chunks.tsv this fetches ONLY:
#   * canonical_execution_transaction_structlog/100/C.parquet (0.5-1.7 GB, never fetched whole):
#       the 8-byte trailer, the 0.2-0.5 MB footer, and the column chunks block_number,
#       transaction_index, index, program_counter, operation, depth, transaction_gas of the row
#       groups whose block_number statistics intersect the selected blocks C+50..C+52
#   * canonical_execution_transaction/1000/T.parquet (T = C rounded down to 1000; never whole):
#       trailer, footer, and the column chunks block_number, transaction_index, gas_used,
#       transaction_type, n_input_zero_bytes, n_input_nonzero_bytes (completeness cross-check)
#   * once: the program_counter column chunk of row group 60 of chunk 23,500,000 (624,599 B,
#     sha256-pinned), the decoder reference that build/verify decode before anything else.
# Validation: HEAD content-length + ETag of every remote object must equal the pins; every range
# response must be HTTP 206 with exactly the requested length; footers must carry the expected
# REQUIRED unsigned columns; and scripts/structlog_pc.py check decodes each chunk and validates each
# selected block (contiguous per-transaction structlog index, canonical cross-check, opcode-step
# program-counter identity, uint16 range). Decode/format errors are fatal; a chunk where no selected
# block validates is logged and counted, and the download fails if more than a third of chunks are such.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="xatu_evm_structlog_program_counter_u16"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
BASE="https://data.ethpandaops.io/xatu/mainnet/databases/default"
UA="openzl-public-datasets-xatu-structlog-pc/1.0"
PY=(python3 -I -B "$RECIPE_DIR/scripts/structlog_pc.py")

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

python3 -I -B "$RECIPE_DIR/scripts/selftest_xatu_pq.py"

# range_get URL START LENGTH DEST : exact-length 206 response or failure (never a full file).
# Resumes a partial .part file with a shifted range; stall-bounded, never time-bounded.
range_get() {
  local url="$1" start="$2" len="$3" dest="$4" end code got attempt have
  end=$((start + len - 1))
  if [ -f "$dest" ] && [ "$(stat -c %s "$dest")" = "$len" ] && [ "${FORCE_DOWNLOAD:-0}" != "1" ]; then
    return 0
  fi
  rm -f "$dest"
  for attempt in 1 2 3 4 5 6 7 8; do
    have="$(stat -c %s "$dest.part" 2>/dev/null || echo 0)"
    if [ "$have" -gt "$len" ]; then rm -f "$dest.part"; have=0; fi
    if [ "$have" -lt "$len" ]; then
      rm -f "$dest.piece"
      code="$(curl --silent --show-error --location --range "$((start + have))-$end" \
        --max-filesize $((len + 4096)) --speed-limit 1024 --speed-time 120 \
        --retry 5 --retry-delay 5 --retry-all-errors --user-agent "$UA" \
        --output "$dest.piece" --write-out '%{http_code}' "$url" || true)"
      # keep whatever a 206 response delivered (a stalled transfer resumes from there next attempt)
      if [ "$code" = "206" ] && [ -f "$dest.piece" ]; then
        cat "$dest.piece" >> "$dest.part"
      fi
      rm -f "$dest.piece"
    else
      code="206"
    fi
    got="$(stat -c %s "$dest.part" 2>/dev/null || echo 0)"
    if [ "$code" = "206" ] && [ "$got" = "$len" ]; then
      mv "$dest.part" "$dest"
      return 0
    fi
    echo "range_get retry $attempt: $url bytes=$((start + have))-$end http=$code got=$got/$len" >&2
    if [ "$code" != "206" ]; then rm -f "$dest.part"; fi
    sleep $((attempt * 5))
  done
  echo "ERROR: range GET failed: $url bytes=$start-$end" >&2
  return 1
}

# pin_check URL SIZE ETAG : HEAD content-length and ETag must equal the pins.
pin_check() {
  local head r_size r_etag
  head="$(curl --silent --show-error --location --head --max-time 60 --retry 5 --retry-delay 5 \
    --retry-all-errors --user-agent "$UA" "$1" | tr -d '\r')"
  r_size="$(awk -F': ' 'tolower($1)=="content-length"{v=$2} END{print v}' <<<"$head")"
  r_etag="$(awk -F': ' 'tolower($1)=="etag"{v=$2} END{print v}' <<<"$head" | tr -d '"')"
  if [ "$r_size" != "$2" ] || [ "$r_etag" != "$3" ]; then
    echo "ERROR: object changed upstream: $1 size=$r_size etag=$r_etag (pinned $2 $3)" >&2
    return 1
  fi
}

# fetch_footer URL SIZE PREFIX DIR : trailer + exact footer range -> DIR/PREFIX_footer.bin
fetch_footer() {
  local url="$1" size="$2" prefix="$3" dir="$4" meta_len flen
  range_get "$url" $((size - 8)) 8 "$dir/${prefix}_tail8.bin"
  meta_len="$("${PY[@]}" footer-len "$dir/${prefix}_tail8.bin")"
  if [ "$meta_len" -le 0 ] || [ "$meta_len" -gt 8000000 ]; then
    echo "ERROR: implausible footer length $meta_len for $url" >&2
    exit 1
  fi
  flen=$((meta_len + 8))
  range_get "$url" $((size - flen)) "$flen" "$dir/${prefix}_footer.bin"
  echo "$size" > "$dir/${prefix}_size.txt"
  FETCHED=$((FETCHED + flen + 8))
}

FETCHED=0

# 0. decoder reference (row group 60 of structlog chunk 23,500,000, program_counter column chunk)
REF_URL="$BASE/canonical_execution_transaction_structlog/100/23500000.parquet"
mkdir -p "$DOWNLOAD_DIR/reference"
pin_check "$REF_URL" 803489148 258fea8f2073fde74bc1f62ae86ef634-96
range_get "$REF_URL" 332030991 624599 "$DOWNLOAD_DIR/reference/rg60.program_counter.bin"
FETCHED=$((FETCHED + 624599))
"${PY[@]}" check-ref "$DOWNLOAD_DIR/reference/rg60.program_counter.bin"

nchunks=0
nbad=0
while IFS=$'\t' read -r chunk sl_size sl_etag sl_lastmod tx_chunk tx_size tx_etag; do
  case "$chunk" in ''|'#'*) continue ;; esac
  sl_url="$BASE/canonical_execution_transaction_structlog/100/$chunk.parquet"
  tx_url="$BASE/canonical_execution_transaction/1000/$tx_chunk.parquet"
  dir="$DOWNLOAD_DIR/$chunk"
  mkdir -p "$dir"
  echo "[$(date -Is)] chunk $chunk (transactions $tx_chunk)"

  # 1. pin checks (size + ETag)
  pin_check "$sl_url" "$sl_size" "$sl_etag"
  pin_check "$tx_url" "$tx_size" "$tx_etag"

  # 2. structlog footer -> planned column chunks of the row groups covering C+50..C+52
  fetch_footer "$sl_url" "$sl_size" sl "$dir"
  "${PY[@]}" plan-sl "$dir/sl_footer.bin" "$sl_size" "$chunk" > "$dir/plan_sl.tsv"
  while IFS=$'\t' read -r rg col start len; do
    range_get "$sl_url" "$start" "$len" "$dir/rg$rg.$col.bin"
    FETCHED=$((FETCHED + len))
  done < "$dir/plan_sl.tsv"

  # 3. transaction footer -> the six cross-check columns
  fetch_footer "$tx_url" "$tx_size" tx "$dir"
  "${PY[@]}" plan-tx "$dir/tx_footer.bin" "$tx_size" "$tx_chunk" > "$dir/plan_tx.tsv"
  while IFS=$'\t' read -r rg col start len; do
    range_get "$tx_url" "$start" "$len" "$dir/tx$rg.$col.bin"
    FETCHED=$((FETCHED + len))
  done < "$dir/plan_tx.tsv"

  # 4. semantic validation of the selected blocks
  rc=0
  "${PY[@]}" check "$dir" "$chunk" "$tx_chunk" || rc=$?
  if [ "$rc" = "3" ]; then
    nbad=$((nbad + 1))
  elif [ "$rc" != "0" ]; then
    echo "ERROR: chunk $chunk failed decoding/validation (exit $rc)" >&2
    exit 1
  fi
  nchunks=$((nchunks + 1))
  echo "[$(date -Is)] chunk $chunk done; cumulative fetched_bytes=$FETCHED"
done < "$RECIPE_DIR/chunks.tsv"

if [ $((nbad * 3)) -gt "$nchunks" ]; then
  echo "ERROR: $nbad of $nchunks chunks have no valid selected block (upstream data changed or incomplete)" >&2
  exit 1
fi
echo "[$(date -Is)] download done dataset=$DATASET_ID chunks=$nchunks chunks_without_valid_block=$nbad fetched_bytes=$FETCHED"
