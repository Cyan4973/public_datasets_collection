#!/usr/bin/env bash
# Footer-driven range projection of the ethPandaOps Xatu mainnet mev_relay_bid_trace daily
# parquet exports (CC BY 4.0). For each of the 52 pinned days (1st and 15th of each month,
# 2024-10-01 .. 2026-11-15) this fetches ONLY:
#   * the parquet footer (FileMetaData, ~0.5-2 MB), via two range GETs (last 8 bytes, then footer)
#   * the column chunks slot, relay_name, builder_pubkey, timestamp_ms and value of the
#     middle row group (index num_row_groups // 2), ~3.5-5 MB per day
# Whole daily files (0.95-3.25 GB) are never fetched.
# Validation: HEAD content-length and ETag must equal the pinned values in dates.tsv (the
# exports are re-written only for recent days; a changed ETag is a hard error), every range
# response must be HTTP 206 with exactly the requested length, the footer must parse with
# the expected schema/codec/row-group layout, and every fetched chunk must decode fully
# (row counts, slot range equal to the footer statistics, plausible timestamps, 32-byte values).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="xatu_mev_relay_builder_bid_value_wei_u64"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
BASE_URL="https://data.ethpandaops.io/xatu/mainnet/databases/default/mev_relay_bid_trace"
UA="openzl-public-datasets-xatu-mev-bids/1.0"
PY=(python3 -I -B "$RECIPE_DIR/scripts/xatu_bids.py")

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

python3 -I -B "$RECIPE_DIR/scripts/selftest_xatu_pq.py"

# range_get URL START LENGTH DEST : exact-length 206 response or failure (never a full file).
range_get() {
  local url="$1" start="$2" len="$3" dest="$4" end code got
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
ndays=0
while IFS=$'\t' read -r day rpath size etag lastmod; do
  case "$day" in ''|'#'*) continue ;; esac
  url="$BASE_URL/$rpath"
  dir="$DOWNLOAD_DIR/$day"
  mkdir -p "$dir"

  # 1. pin check: size + ETag of the remote object
  head="$(curl --silent --show-error --location --head --max-time 60 --retry 5 --retry-delay 5 \
    --retry-all-errors --user-agent "$UA" "$url" | tr -d '\r')"
  r_size="$(awk -F': ' 'tolower($1)=="content-length"{v=$2} END{print v}' <<<"$head")"
  r_etag="$(awk -F': ' 'tolower($1)=="etag"{v=$2} END{print v}' <<<"$head" | tr -d '"')"
  if [ "$r_size" != "$size" ] || [ "$r_etag" != "$etag" ]; then
    echo "ERROR: $day remote object changed: size=$r_size etag=$r_etag (pinned $size $etag)" >&2
    exit 1
  fi

  # 2. footer: last 8 bytes -> metadata length -> exact footer range
  range_get "$url" $((size - 8)) 8 "$dir/tail8.bin"
  meta_len="$("${PY[@]}" footer-len "$dir/tail8.bin")"
  if [ "$meta_len" -le 0 ] || [ "$meta_len" -gt 16000000 ]; then
    echo "ERROR: $day implausible footer length $meta_len" >&2
    exit 1
  fi
  flen=$((meta_len + 8))
  range_get "$url" $((size - flen)) "$flen" "$dir/footer.bin"

  # 3. plan the middle row group from the footer, then fetch its five column chunks
  "${PY[@]}" plan "$dir/footer.bin" "$size" > "$dir/plan.tsv"
  day_bytes=$flen
  while IFS=$'\t' read -r rg col start len; do
    range_get "$url" "$start" "$len" "$dir/rg$rg.$col.bin"
    day_bytes=$((day_bytes + len))
  done < "$dir/plan.tsv"

  # 4. semantic validation: decode every fetched chunk
  "${PY[@]}" check "$dir" "$size"
  total=$((total + day_bytes + 8))
  ndays=$((ndays + 1))
  echo "[$(date -Is)] $day ok bytes=$day_bytes"
done < "$RECIPE_DIR/dates.tsv"

echo "[$(date -Is)] download done dataset=$DATASET_ID days=$ndays fetched_bytes=$total"
