#!/usr/bin/env bash
# Pin the partitions used by this recipe (metadata only: HEAD + 8-byte trailer + footer per file).
# Rule: targets T_k = 11,000,000 + 50,000 * k for k = 0..308 (last target 26,400,000). For each
# target, take the first 1000-block chunk C >= T_k whose canonical_execution_erc20_transfers export
# has a valid footer with the 5 needed columns, >= 10,000 rows, and block_number statistics spanning
# exactly C..C+999 (skips empty/partial upstream exports). A target with no such chunk among the
# 40 chunks C = T_k .. T_k + 39,000 (an upstream gap) is skipped and recorded. Writes partitions.tsv
# (chunk, content-length, ETag, Last-Modified) and partitions_footer.tsv (rows and planned
# column-chunk bytes, used to state the expected download size).
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
BASE="https://data.ethpandaops.io/xatu/mainnet/databases/default/canonical_execution_erc20_transfers/1000"
UA="openzl-public-datasets-xatu-usdc/1.0"
PY=(python3 -I -B "$RECIPE_DIR/scripts/usdc.py")
FIRST=11000000
STEP=50000
N=309
TMP="$(mktemp -d /tmp/xatu_usdc_discover.XXXXXX)"
trap 'rm -rf "$TMP"' EXIT

head_of() {
  local h
  h="$(curl -sS --location --head --max-time 60 --retry 5 --retry-delay 5 --retry-all-errors \
    --user-agent "$UA" "$1" | tr -d '\r')" || true
  printf '%s\t%s\t%s\n' \
    "$(awk -F': ' 'tolower($1)=="content-length"{v=$2} END{print v}' <<<"$h")" \
    "$(awk -F': ' 'tolower($1)=="etag"{v=$2} END{print v}' <<<"$h" | tr -d '"')" \
    "$(awk -F': ' 'tolower($1)=="last-modified"{v=$2} END{print v}' <<<"$h")"
}

out="$RECIPE_DIR/partitions.tsv.new"
fout="$RECIPE_DIR/partitions_footer.tsv.new"
echo "# chunk	size	etag	last_modified   (pinned $(date -u +%Y-%m-%d) by discover.sh)" > "$out"
echo "# chunk	num_rows	planned_column_chunk_bytes	footer_bytes" > "$fout"
last=0
for k in $(seq 0 $((N - 1))); do
  t=$((FIRST + STEP * k))
  c=$(( t > last ? t : last + 1000 ))
  found=""
  for step in $(seq 1 40); do
    url="$BASE/$c.parquet"
    IFS=$'\t' read -r ts te tl < <(head_of "$url")
    if [ -n "$ts" ] && [ "$ts" -ge 100000 ]; then
      curl -sS --fail --user-agent "$UA" -r "$((ts - 8))-$((ts - 1))" -o "$TMP/t8" "$url"
      L="$("${PY[@]}" footer-len "$TMP/t8")"
      curl -sS --fail --user-agent "$UA" -r "$((ts - L - 8))-$((ts - 1))" -o "$TMP/ft" "$url"
      if IFS=$'\t' read -r nrows lo hi cb < <("${PY[@]}" footer-info "$TMP/ft" "$ts" "$c") \
         && [ "$lo" = "$c" ] && [ "$hi" = "$((c + 999))" ] && [ "$nrows" -ge 10000 ]; then
        found=1
        break
      fi
      echo "skip $c: rows=${nrows:-?} blocks=${lo:-?}..${hi:-?}" >&2
    else
      echo "skip $c: size=$ts" >&2
    fi
    c=$((c + 1000))
  done
  if [ -z "$found" ]; then
    # upstream gap (empty 383-byte or partial exports): skip this target rather than drift into the next
    echo "target $t skipped: no usable export in chunks $t..$((t + 39000))" >&2
    echo "# skipped target $t: no usable export in chunks $t..$((t + 39000)) (upstream gap)" >> "$fout"
    continue
  fi
  [ -n "$te" ] || { echo "ERROR: chunk $c has no ETag" >&2; exit 1; }
  printf '%s\t%s\t%s\t%s\n' "$c" "$ts" "$te" "$tl" >> "$out"
  printf '%s\t%s\t%s\t%s\n' "$c" "$nrows" "$cb" "$((L + 8))" >> "$fout"
  [ "$c" != "$t" ] && echo "target $t -> chunk $c" >&2
  last=$c
done
mv "$out" "$RECIPE_DIR/partitions.tsv"
mv "$fout" "$RECIPE_DIR/partitions_footer.tsv"
echo "wrote $(grep -vc '^#' "$RECIPE_DIR/partitions.tsv") partitions"
awk -F'\t' '!/^#/{r+=$2; b+=$3+$4+8} END{printf "total_rows=%d planned_fetch_bytes=%d\n", r, b}' "$RECIPE_DIR/partitions_footer.tsv"
