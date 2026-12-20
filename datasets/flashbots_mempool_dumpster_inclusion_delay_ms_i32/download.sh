#!/usr/bin/env bash
# Column-projected download of Flashbots Mempool Dumpster daily parquet files.
# For each pinned day in days.tsv: fetch the exact footer tail (validated by
# pinned SHA-256), derive the byte ranges of the four projected INT64 column
# chunks (timestamp, includedAtBlockHeight, includedBlockTimestamp,
# inclusionDelayMs) for every row group, range-GET exactly those bytes, fetch
# the day's _summary.txt, and decode every page (gzip CRC, value counts) and
# cross-check unique/included/not-included counts against the summary
# (within 10 rows) and the D+1 06:00 UTC inclusion-cutoff regime bound.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="flashbots_mempool_dumpster_inclusion_delay_ms_i32"
DL="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
BASE="https://mempool-dumpster.flashbots.net/ethereum/mainnet"
UA="openzl-public-datasets-mempool-dumpster/1.0"
PY="$RECIPE_DIR/scripts/mdpq.py"

mkdir -p "$DL" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

CURL_SMALL=(curl --fail --silent --show-error --location --retry 10 --retry-delay 5
  --retry-all-errors --connect-timeout 30 --speed-limit 1024 --speed-time 120 --user-agent "$UA")

# License / identity check on the landing page (small).
"${CURL_SMALL[@]}" --max-time 120 -o "$DL/landing.html.part" "https://mempool-dumpster.flashbots.net/index.html"
mv "$DL/landing.html.part" "$DL/landing.html"
grep -qi "Mempool Dumpster" "$DL/landing.html" || { echo "FATAL: landing page identity changed" >&2; exit 1; }
grep -qiE "CC-?0|creativecommons.org/publicdomain/zero" "$DL/landing.html" \
  || { echo "FATAL: CC0 dedication not found on landing page" >&2; exit 1; }
echo "license_check=ok (CC0 dedication present on landing page)"

fetch_range() {  # url start end expected_len out
  local url="$1" start="$2" end="$3" len="$4" out="$5"
  if [ -f "$out" ] && [ "$(stat -c %s "$out")" = "$len" ]; then
    return 0
  fi
  rm -f "$out"
  local part="$out.part"
  if [ -f "$part" ] && [ "$(stat -c %s "$part")" -gt "$len" ]; then rm -f "$part"; fi
  local have=0 attempt=0
  while :; do
    have=0; [ -f "$part" ] && have="$(stat -c %s "$part")"
    [ "$have" = "$len" ] && break
    attempt=$((attempt + 1))
    [ "$attempt" -gt 6 ] && { echo "FATAL: range fetch failed $url $start-$end" >&2; return 1; }
    # Each attempt writes its own file (curl truncates it on internal retries),
    # then whatever arrived (a prefix of the requested sub-range) is appended.
    # --max-filesize aborts if the server ignores Range and sends the whole file.
    rm -f "$part.try"
    "${CURL_SMALL[@]}" --max-filesize "$((len - have + 1024))" \
      -r "$((start + have))-$end" -o "$part.try" "$url" || sleep 5
    if [ -f "$part.try" ]; then
      if [ "$(( have + $(stat -c %s "$part.try") ))" -gt "$len" ]; then
        echo "FATAL: oversized range response for $url $start-$end" >&2; rm -f "$part.try"; return 1
      fi
      cat "$part.try" >> "$part"; rm -f "$part.try"
    fi
  done
  mv "$part" "$out"
}

ndays=0
while IFS=$'\t' read -r day pbytes flen fsha nrows nrg cbytes; do
  [ -z "$day" ] && continue
  case "$day" in \#*) continue ;; esac
  month="${day:0:7}"
  url="$BASE/$month/$day.parquet"
  ddir="$DL/$day"
  mkdir -p "$ddir"
  if [ -f "$ddir/.complete" ]; then
    # Re-check cached days against the current pins and validation rules.
    python3 -I "$PY" plan "$ddir/footer_tail.bin" "$ddir/plan.tsv" --expect-sha256 "$fsha" --expect-rows "$nrows"
    python3 -I "$PY" validate-chunks "$ddir" "$ddir/summary.txt" "$day"
    ndays=$((ndays + 1)); echo "cache_hit day=$day"; continue
  fi
  # Confirm the object is unchanged in size.
  live="$("${CURL_SMALL[@]}" --max-time 60 -I "$url" | tr -d '\r' | awk 'tolower($1)=="content-length:"{v=$2} END{print v}')"
  if [ "$live" != "$pbytes" ]; then
    echo "FATAL: $day parquet size $live != pinned $pbytes" >&2; exit 1
  fi
  tlen=$((flen + 8))
  fetch_range "$url" "$((pbytes - tlen))" "$((pbytes - 1))" "$tlen" "$ddir/footer_tail.bin"
  python3 -I "$PY" plan "$ddir/footer_tail.bin" "$ddir/plan.tsv" --expect-sha256 "$fsha" --expect-rows "$nrows"
  total=0
  while IFS=$'\t' read -r name s e len; do
    fetch_range "$url" "$s" "$e" "$len" "$ddir/$name"
    total=$((total + len))
  done < "$ddir/plan.tsv"
  if [ "$total" != "$cbytes" ]; then
    echo "FATAL: $day chunk bytes $total != pinned $cbytes" >&2; exit 1
  fi
  "${CURL_SMALL[@]}" --max-time 120 -o "$ddir/summary.txt.part" "$BASE/$month/${day}_summary.txt"
  mv "$ddir/summary.txt.part" "$ddir/summary.txt"
  python3 -I "$PY" validate-chunks "$ddir" "$ddir/summary.txt" "$day"
  touch "$ddir/.complete"
  ndays=$((ndays + 1))
  echo "day=$day chunk_bytes=$total done"
done < "$RECIPE_DIR/days.tsv"

expected="$(grep -vc '^#' "$RECIPE_DIR/days.tsv")"
[ "$ndays" = "$expected" ] || { echo "FATAL: completed $ndays of $expected days" >&2; exit 1; }
echo "[$(date -Is)] download done dataset=$DATASET_ID days=$ndays bytes=$(du -sb "$DL" | cut -f1)"
