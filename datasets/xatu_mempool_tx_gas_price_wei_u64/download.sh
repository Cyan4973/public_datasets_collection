#!/usr/bin/env bash
# Footer-driven range projection of the ethPandaOps Xatu mainnet mempool_transaction daily
# parquet exports (CC BY 4.0). For each of the 49 pinned pre-Dencun days in dates.tsv
# (1st, 8th, 15th and 22nd of each month, 2023-03-08 .. 2024-03-08) this fetches ONLY:
#   * the parquet footer (FileMetaData, 13-60 KB), via two range GETs (last 8 bytes, then footer)
#   * the gas_price and meta_client_name column chunks of EVERY row group (3.7-27 MB per day)
# Whole daily files (84-520 MB for these days, GBs for later days) are never fetched.
# Validation: HEAD content-length and ETag must equal the pinned values in dates.tsv, the
# footer SHA-256 must equal the pinned value (this pins every chunk offset and length), every
# range response must be HTTP 206 with exactly the requested length, the planned chunk bytes
# must equal the pinned total, and every fetched chunk must decode fully (row counts, 16-byte
# gas_price values, exactly one 'ams3' sentry name equal to the pinned one, >= 100,000 rows
# from that sentry).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="xatu_mempool_tx_gas_price_wei_u64"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
BASE_URL="https://data.ethpandaops.io/xatu/mainnet/databases/default/mempool_transaction"
UA="openzl-public-datasets-xatu-mempool/1.0"
PY=(python3 -I -B "$RECIPE_DIR/scripts/mempool_gp.py")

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
while IFS=$'\t' read -r day rpath size etag lastmod fbytes fsha nrows nrg planned sentry; do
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

  # 2. footer: exact pinned range, then SHA-256 against the pin
  range_get "$url" $((size - fbytes)) "$fbytes" "$dir/footer.bin"
  got_sha="$(sha256sum "$dir/footer.bin" | cut -d' ' -f1)"
  if [ "$got_sha" != "$fsha" ]; then
    echo "ERROR: $day footer sha256 $got_sha != pinned $fsha" >&2
    rm -f "$dir/footer.bin"
    exit 1
  fi
  IFS=$'\t' read -r f_rows f_rg f_planned _ < <("${PY[@]}" footer-info "$dir/footer.bin" "$size")
  if [ "$f_rows" != "$nrows" ] || [ "$f_rg" != "$nrg" ] || [ "$f_planned" != "$planned" ]; then
    echo "ERROR: $day footer layout differs from dates.tsv" >&2
    exit 1
  fi

  # 3. gas_price + meta_client_name chunks of every row group
  "${PY[@]}" plan "$dir/footer.bin" "$size" > "$dir/plan.tsv"
  day_bytes=$fbytes
  while IFS=$'\t' read -r rg col start len; do
    range_get "$url" "$start" "$len" "$dir/rg$rg.$col.bin"
    day_bytes=$((day_bytes + len))
  done < "$dir/plan.tsv"

  # 4. semantic validation: decode every fetched chunk
  "${PY[@]}" check "$dir" "$size" "$fsha" "$sentry"
  total=$((total + day_bytes))
  ndays=$((ndays + 1))
  echo "[$(date -Is)] $day ok bytes=$day_bytes"
done < "$RECIPE_DIR/dates.tsv"

echo "[$(date -Is)] download done dataset=$DATASET_ID days=$ndays fetched_bytes=$total"
