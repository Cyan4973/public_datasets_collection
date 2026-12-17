#!/usr/bin/env bash
# Footer-driven range projection of the ethPandaOps Xatu mainnet libp2p_handle_status daily
# parquet exports (CC BY 4.0), for every day 2024-04-24 .. 2025-04-07 (dates.tsv, 349 days).
# For each day this fetches ONLY:
#   * the parquet footer (FileMetaData, ~3-5 KB), via two range GETs (last 8 bytes, then footer)
#   * three column chunks of the single row group: latency_milliseconds (the emitted
#     quantity, ~5-150 KB), error (~0.3-0.6 KB, to drop failed requests) and meta_client_name
#     (~0.5-9 KB, only to assert the pinned four-sentry fleet; never emitted)
# Empty days (0 rows: 2024-04-25, 2024-06-30) fetch only the footer.
# Validation: HEAD content-length and ETag must equal the pinned values in dates.tsv; every
# range response must be HTTP 206 with exactly the requested length; the footer must match the
# pinned schema variant, row count and error count, latency must be FLBA(5) DECIMAL(10,3), the
# protocol must be /eth2/beacon_chain/req/status/1/ssz_snappy throughout; every fetched chunk
# must decode fully (latency range equal to the footer statistics, error count, fleet).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="xatu_libp2p_handle_status_latency_us_u32"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
BASE_URL="https://data.ethpandaops.io/xatu/mainnet/databases/default/libp2p_handle_status"
UA="openzl-public-datasets-xatu-libp2p-status/1.0"
PY=(python3 -I -B "$RECIPE_DIR/scripts/xatu_status.py")

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

# Synthetic self-tests: the shared parquet reader of the accepted MEV recipe, then this
# recipe's OPTIONAL-column / FLBA(5) decimal additions.
python3 -I -B "$REPO_ROOT/datasets/xatu_mev_relay_builder_bid_value_wei_u64/scripts/selftest_xatu_pq.py"
python3 -I -B "$RECIPE_DIR/scripts/selftest_status.py"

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
nempty=0
while IFS=$'\t' read -r day rpath size etag lastmod rows errs variant; do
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
  if [ "$meta_len" -le 0 ] || [ "$meta_len" -gt 1000000 ] || [ "$meta_len" -ge "$size" ]; then
    echo "ERROR: $day implausible footer length $meta_len" >&2
    exit 1
  fi
  flen=$((meta_len + 8))
  range_get "$url" $((size - flen)) "$flen" "$dir/footer.bin"

  # 3. validate the footer against the pins and plan the three column chunks
  "${PY[@]}" plan "$dir/footer.bin" "$size" "$rows" "$errs" "$variant" > "$dir/plan.tsv"
  day_bytes=$((flen + 8))
  while IFS=$'\t' read -r col start len; do
    [ -n "$col" ] || continue
    range_get "$url" "$start" "$len" "$dir/$col.bin"
    day_bytes=$((day_bytes + len))
  done < "$dir/plan.tsv"

  # 4. semantic validation: decode every fetched chunk
  "${PY[@]}" check "$dir" "$size" "$rows" "$errs" "$variant"
  [ "$rows" = "0" ] && nempty=$((nempty + 1))
  total=$((total + day_bytes))
  ndays=$((ndays + 1))
  echo "[$(date -Is)] $day ok rows=$rows bytes=$day_bytes"
done < "$RECIPE_DIR/dates.tsv"

if [ "$ndays" != "349" ]; then
  echo "ERROR: expected 349 pinned days, processed $ndays" >&2
  exit 1
fi
echo "[$(date -Is)] download done dataset=$DATASET_ID days=$ndays empty_days=$nempty fetched_bytes=$total"
