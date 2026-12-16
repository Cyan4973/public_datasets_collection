#!/usr/bin/env bash
# Author-phase discovery (metadata only: HEAD requests plus ~2.5 KB footer range GETs). Chooses N
# evenly spaced 1000-block partitions between the first full post-Merge chunk (15,538,000) and
# END_CHUNK, and pins the content-length + ETag of each transaction file and of the matching
# block file. Writes partitions.tsv next to this script. Not part of the download/build/verify
# contract; scratch goes to a temporary directory.
#
# Selection rule: target_k = FIRST + round(k * (END - FIRST) / (N - 1) / 1000) * 1000, k = 0..N-1;
# the partition used is the first chunk c >= target_k (stepping 1000, at most 40 steps, never
# reusing a chunk) whose transaction export is non-trivial (>= 1 MB) and whose footer statistics
# span exactly blocks c .. c+999. This skips the empty 669-byte exports that upstream holds for
# a gap near blocks 23,27x,000-23,29x,000 (2025-09).
# END_CHUNK = 26,400,000 (2026-11-12 UTC) leaves a month of margin before the most recent
# exports (2026-12), which upstream still rewrites. Every chunk probed up to 26,630,000
# (2026-12-14) satisfies block.gas_used == sum(receipt gas_used), so no EIP-8037 accounting is in range.
set -euo pipefail
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
FIRST=15538000
END_CHUNK=26400000
N=130
BASE="https://data.ethpandaops.io/xatu/mainnet/databases/default"
UA="openzl-public-datasets-xatu-tx-gas/1.0"
PY=(python3 -I -B "$RECIPE_DIR/scripts/gasused.py")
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

out="$RECIPE_DIR/partitions.tsv.new"
echo "# chunk	tx_size	tx_etag	block_size	block_etag	tx_last_modified   (pinned $(date -u +%Y-%m-%d) by discover.sh)" > "$out"
last=0
for t in $(python3 -c "
F, E, N = $FIRST, $END_CHUNK, $N
for k in range(N):
    print(F + round(k * (E - F) / (N - 1) / 1000) * 1000)
"); do
  c=$(( t > last ? t : last + 1000 ))
  found=""
  for step in $(seq 1 40); do
    IFS=$'\t' read -r ts te tl < <(head_of "$BASE/canonical_execution_transaction/1000/$c.parquet")
    if [ -n "$ts" ] && [ "$ts" -ge 1000000 ]; then
      url="$BASE/canonical_execution_transaction/1000/$c.parquet"
      curl -sS --fail -r "$((ts - 8))-$((ts - 1))" -o "$TMP/t8" "$url"
      L="$("${PY[@]}" footer-len "$TMP/t8")"
      curl -sS --fail -r "$((ts - L - 8))-$((ts - 1))" -o "$TMP/ft" "$url"
      IFS=$'\t' read -r nrows lo hi < <("${PY[@]}" footer-info "$TMP/ft" "$ts" "$c")
      if [ "$lo" = "$c" ] && [ "$hi" = "$((c + 999))" ] && [ "$nrows" -ge 10000 ]; then
        found=1
        break
      fi
      echo "skip $c: rows=$nrows blocks=$lo..$hi" >&2
    else
      echo "skip $c: size=$ts" >&2
    fi
    c=$((c + 1000))
  done
  [ -n "$found" ] || { echo "ERROR: no usable partition at or after $t" >&2; exit 1; }
  IFS=$'\t' read -r bs be bl < <(head_of "$BASE/canonical_execution_block/1000/$c.parquet")
  if [ -z "$te" ] || [ -z "$bs" ] || [ -z "$be" ]; then
    echo "ERROR: chunk $c HEAD failed" >&2
    exit 1
  fi
  printf '%s\t%s\t%s\t%s\t%s\t%s\n' "$c" "$ts" "$te" "$bs" "$be" "$tl" >> "$out"
  [ "$c" != "$t" ] && echo "target $t -> chunk $c" >&2
  last=$c
done
mv "$out" "$RECIPE_DIR/partitions.tsv"
echo "wrote $(grep -vc '^#' "$RECIPE_DIR/partitions.tsv") partitions"
