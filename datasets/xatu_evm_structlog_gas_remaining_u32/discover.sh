#!/usr/bin/env bash
# Author-phase discovery (metadata only: HEAD requests plus 8-byte tails and ~0.2-0.5 MB footer range
# GETs). Chooses N = 40 100-block structlog chunks spread evenly over the populated pre-Fusaka export
# window W1 = 22,731,300 .. 23,716,300 and pins content-length, ETag and Last-Modified of each structlog
# object and of the 1000-block canonical_execution_transaction object that contains it.
# Writes chunks.tsv next to this script. Not part of the download/build/verify contract.
#
# Targets sit at the midpoints of N equal slices of W1:
#   target_k = W1_start + round((k + 0.5) * 985,000 / N / 100) * 100,  k = 0 .. N-1
# The chunk used is the first chunk c >= target_k (stepping 100, at most 200 steps, never reusing a chunk)
# that is NOT one of the 30 chunks of the accepted xatu_evm_structlog_program_counter_u16 (its chunks.tsv),
# whose transaction export (1000-block file containing c) is >= 1 MB with footer block_number statistics
# spanning exactly its 1000 blocks, whose structlog export is >= 10 MB and whose footer block_number
# statistics span exactly c .. c+99 (a complete export).
# The structlog exports after W1 (about 23,721,300 .. 24,041,300) are empty 620/647-byte files (re-checked
# 2026-12-22) and the window stays ~220,000 blocks before Fusaka (EIP-7825), so no fork is straddled.
set -euo pipefail
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
FIRST=22731300
W1_END=23716300
N=40
BASE="https://data.ethpandaops.io/xatu/mainnet/databases/default"
UA="openzl-public-datasets-xatu-structlog-gas/1.0"
PY=(python3 -I -B "$RECIPE_DIR/scripts/structlog_gas.py")
PC_TSV="$REPO_ROOT/datasets/xatu_evm_structlog_program_counter_u16/chunks.tsv"
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT
PC_LIST=" $(grep -v '^#' "$PC_TSV" | cut -f1 | tr '\n' ' ') "

head_of() {  # url -> "size<TAB>etag<TAB>last-modified"
  local h
  h="$(curl --silent --show-error --location --head --connect-timeout 30 --speed-limit 1 --speed-time 60 --retry 5 --retry-delay 5 \
    --retry-all-errors --user-agent "$UA" "$1" | tr -d '\r')"
  printf '%s\t%s\t%s\n' \
    "$(awk -F': ' 'tolower($1)=="content-length"{v=$2} END{print v}' <<<"$h")" \
    "$(awk -F': ' 'tolower($1)=="etag"{v=$2} END{print v}' <<<"$h" | tr -d '"')" \
    "$(awk -F': ' 'tolower($1)=="last-modified"{v=$2} END{print v}' <<<"$h")"
}

out="$RECIPE_DIR/chunks.tsv.new"
echo "# chunk	sl_size	sl_etag	sl_last_modified	tx_chunk	tx_size	tx_etag	tx_last_modified   (pinned $(date -u +%Y-%m-%d) by discover.sh; blocks C+20, C+21 used)" > "$out"
last=0
last_txc=""
for t in $(python3 -c "
W1, W1E, N = $FIRST, $W1_END, $N
for k in range(N):
    print(W1 + round((k + 0.5) * (W1E - W1) / N / 100) * 100)
"); do
  c=$(( t > last ? t : last + 100 ))
  found=""
  for step in $(seq 1 200); do
    if [[ "$PC_LIST" == *" $c "* ]]; then
      echo "skip $c: used by xatu_evm_structlog_program_counter_u16" >&2
      c=$((c + 100))
      continue
    fi
    txc=$((c - c % 1000))
    if [ "$txc" != "$last_txc" ]; then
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
        echo "chunk $c rows=$nrows rgs=$nrg selected_rgs=$nsel selected_bytes=$selbytes footer=$((L + 8))" >&2
        break
      fi
      echo "skip $c: blocks=$lo..$hi selected_rgs=$nsel" >&2
    else
      echo "skip $c: size=$ss" >&2
    fi
    c=$((c + 100))
  done
  [ -n "$found" ] || { echo "ERROR: no usable chunk at or after $t" >&2; exit 1; }
  printf '%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\n' "$c" "$ss" "$se" "$sl" "$txc" "$ts" "$te" "$tl" >> "$out"
  [ "$c" != "$t" ] && echo "target $t -> chunk $c" >&2
  last=$c
done
mv "$out" "$RECIPE_DIR/chunks.tsv"
"${PY[@]}" check-chunks "$RECIPE_DIR"
