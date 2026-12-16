#!/usr/bin/env bash
# Author-phase discovery (metadata only: HEAD requests plus 8-byte tails and ~0.2-0.4 MB footer range
# GETs of the structlog exports). Chooses N evenly spaced 100-block structlog chunks over the whole
# export window (22,731,300 .. 24,294,200) and pins the content-length + ETag of each structlog
# object and of the 1000-block canonical_execution_transaction object that contains it.
# Writes chunks.tsv next to this script. Not part of the download/build/verify contract.
#
# Upstream holds empty ~620-byte exports for a long stretch inside the window (seen on 2026-12-16 at
# every 5000-block probe from 23,721,300 to 24,041,300, i.e. roughly 2025-11-02 .. 2025-12-17), so the
# targets are spread evenly over the two populated windows W1 = 22,731,300 .. 23,716,300 and
# W2 = 24,046,300 .. 24,294,200 laid end to end (1,232,900 blocks):
# pos_k = round(k * 1,232,900 / (N - 1) / 100) * 100, target_k = W1_start + pos_k inside W1, else
# W2_start + (pos_k - 985,000). The chunk used is the first chunk c >= target_k (stepping 100, at most 200 steps, never reusing a
# chunk) whose transaction export (1000-block file containing c) is >= 1 MB with footer
# block_number statistics spanning exactly its 1000 blocks, whose structlog export is >= 10 MB, whose footer block_number statistics span exactly
# c .. c+99 (a complete export). Empty upstream exports
# (e.g. 24,000,000.parquet: 647 bytes, 0 row groups) are skipped by the size test.
set -euo pipefail
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
FIRST=22731300
LAST=24294200
W1_END=23716300
W2_START=24046300
N=30
BASE="https://data.ethpandaops.io/xatu/mainnet/databases/default"
UA="openzl-public-datasets-xatu-structlog-pc/1.0"
PY=(python3 -I -B "$RECIPE_DIR/scripts/structlog_pc.py")
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT

head_of() {  # url -> "size<TAB>etag<TAB>last-modified"
  local h
  h="$(curl --silent --show-error --location --head --max-time 60 --retry 5 --retry-delay 5 \
    --retry-all-errors --user-agent "$UA" "$1" | tr -d '\r')"
  printf '%s\t%s\t%s\n' \
    "$(awk -F': ' 'tolower($1)=="content-length"{v=$2} END{print v}' <<<"$h")" \
    "$(awk -F': ' 'tolower($1)=="etag"{v=$2} END{print v}' <<<"$h" | tr -d '"')" \
    "$(awk -F': ' 'tolower($1)=="last-modified"{v=$2} END{print v}' <<<"$h")"
}

out="$RECIPE_DIR/chunks.tsv.new"
echo "# chunk	sl_size	sl_etag	sl_last_modified	tx_chunk	tx_size	tx_etag   (pinned $(date -u +%Y-%m-%d) by discover.sh; blocks C+50..C+52 used)" > "$out"
last=0
for t in $(python3 -c "
W1, W1E, W2, W2E, N = $FIRST, $W1_END, $W2_START, $LAST, $N
span1 = W1E - W1
total = span1 + (W2E - W2)
for k in range(N):
    pos = round(k * total / (N - 1) / 100) * 100
    print(W1 + pos if pos <= span1 else W2 + pos - span1)
"); do
  c=$(( t > last ? t : last + 100 ))
  found=""
  for step in $(seq 1 200); do
    txc=$((c - c % 1000))
    if [ "$txc" != "${last_txc:-}" ]; then
      txurl="$BASE/canonical_execution_transaction/1000/$txc.parquet"
      IFS=$'\t' read -r ts te tl < <(head_of "$txurl")
      last_txc=$txc
      txok=""
      if [ -n "$ts" ] && [ "$ts" -ge 1000000 ] && [ -n "$te" ]; then
        curl -sS --fail -r "$((ts - 8))-$((ts - 1))" -o "$TMP/x8" "$txurl"
        XL="$("${PY[@]}" footer-len "$TMP/x8")"
        curl -sS --fail -r "$((ts - XL - 8))-$((ts - 1))" -o "$TMP/xf" "$txurl"
        IFS=$'\t' read -r xrows xlo xhi < <("${PY[@]}" tx-footer-info "$TMP/xf" "$ts" "$txc")
        [ "$xlo" = "$txc" ] && [ "$xhi" = "$((txc + 999))" ] && txok=1
      fi
    fi
    if [ -z "$txok" ]; then
      echo "skip $c: transaction export $txc size=$ts blocks=${xlo:-}..${xhi:-}" >&2
      c=$((c + 100))
      continue
    fi
    url="$BASE/canonical_execution_transaction_structlog/100/$c.parquet"
    IFS=$'\t' read -r ss se sl < <(head_of "$url")
    if [ -n "$ss" ] && [ "$ss" -ge 10000000 ]; then
      curl -sS --fail -r "$((ss - 8))-$((ss - 1))" -o "$TMP/t8" "$url"
      L="$("${PY[@]}" footer-len "$TMP/t8")"
      curl -sS --fail -r "$((ss - L - 8))-$((ss - 1))" -o "$TMP/ft" "$url"
      IFS=$'\t' read -r nrows lo hi nrg nsel selbytes < <("${PY[@]}" footer-info "$TMP/ft" "$ss" "$c")
      if [ "$lo" = "$c" ] && [ "$hi" = "$((c + 99))" ] && [ "$nsel" -ge 1 ]; then
        found=1
        echo "chunk $c rows=$nrows rgs=$nrg selected_rgs=$nsel selected_bytes=$selbytes" >&2
        break
      fi
      echo "skip $c: blocks=$lo..$hi selected_rgs=$nsel" >&2
    else
      echo "skip $c: size=$ss" >&2
    fi
    c=$((c + 100))
  done
  [ -n "$found" ] || { echo "ERROR: no usable chunk at or after $t" >&2; exit 1; }
  printf '%s\t%s\t%s\t%s\t%s\t%s\t%s\n' "$c" "$ss" "$se" "$sl" "$txc" "$ts" "$te" >> "$out"
  [ "$c" != "$t" ] && echo "target $t -> chunk $c" >&2
  last=$c
done
mv "$out" "$RECIPE_DIR/chunks.tsv"
echo "wrote $(grep -vc '^#' "$RECIPE_DIR/chunks.tsv") chunks"
