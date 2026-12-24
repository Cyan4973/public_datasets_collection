#!/usr/bin/env bash
# Pin the days used by this recipe (metadata only: HEAD, 8-byte trailer, footer, and the first
# 16 KiB of each row group's meta_client_name chunk, which holds its dictionary page).
# Rule: the 1st, 8th, 15th and 22nd of each month from 2023-03-08 (the first such day after
# the table starts on 2023-03-03) to 2024-03-08 (the last such day before the Dencun upgrade
# on 2024-03-13). For each day this records content-length, ETag, Last-Modified, the footer
# length and SHA-256, rows, row groups, the planned gas_price + meta_client_name chunk bytes,
# and the single client name containing "ams3" (the Amsterdam sentry); a day without exactly
# one such name is a hard error. Writes dates.tsv.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
BASE="https://data.ethpandaops.io/xatu/mainnet/databases/default/mempool_transaction"
UA="openzl-public-datasets-xatu-mempool/1.0"
PY=(python3 -I -B "$RECIPE_DIR/scripts/mempool_gp.py")
TMP="$(mktemp -d /tmp/xatu_mempool_discover.XXXXXX)"
trap 'rm -rf "$TMP"' EXIT

days=()
for ym in 2023-03 2023-04 2023-05 2023-06 2023-07 2023-08 2023-09 2023-10 2023-11 2023-12 \
          2024-01 2024-02 2024-03; do
  for dd in 01 08 15 22; do
    d="$ym-$dd"
    [[ "$d" < "2023-03-08" || "$d" > "2024-03-08" ]] && continue
    days+=("$d")
  done
done

out="$RECIPE_DIR/dates.tsv.new"
printf '# date\tremote_path\tsize_bytes\tetag\tlast_modified\tfooter_bytes\tfooter_sha256\tnum_rows\trow_groups\tplanned_chunk_bytes\tams3_sentry   (pinned %s by discover.sh)\n' "$(date -u +%Y-%m-%d)" > "$out"
for d in "${days[@]}"; do
  y=${d:0:4}; m=$((10#${d:5:2})); dd=$((10#${d:8:2}))
  rpath="$y/$m/$dd.parquet"
  url="$BASE/$rpath"
  h="$(curl -sS --location --head --max-time 60 --retry 5 --retry-delay 5 --retry-all-errors \
    --user-agent "$UA" "$url" | tr -d '\r')"
  size="$(awk -F': ' 'tolower($1)=="content-length"{v=$2} END{print v}' <<<"$h")"
  etag="$(awk -F': ' 'tolower($1)=="etag"{v=$2} END{print v}' <<<"$h" | tr -d '"')"
  lastmod="$(awk -F': ' 'tolower($1)=="last-modified"{v=$2} END{print v}' <<<"$h")"
  [ -n "$size" ] && [ -n "$etag" ] || { echo "ERROR: $d: no content-length/ETag" >&2; exit 1; }
  curl -sS --fail --user-agent "$UA" -r "$((size - 8))-$((size - 1))" -o "$TMP/t8" "$url"
  L="$("${PY[@]}" footer-len "$TMP/t8")"
  curl -sS --fail --user-agent "$UA" -r "$((size - L - 8))-$((size - 1))" -o "$TMP/ft" "$url"
  IFS=$'\t' read -r nrows nrg planned fsha < <("${PY[@]}" footer-info "$TMP/ft" "$size")
  names=""
  while IFS=$'\t' read -r rg col start len; do
    [ "$col" = "meta_client_name" ] || continue
    n=$(( len < 16384 ? len : 16384 ))
    curl -sS --fail --user-agent "$UA" -r "$start-$((start + n - 1))" -o "$TMP/cn" "$url"
    names+="$("${PY[@]}" dict-names "$TMP/cn")"$'\n'
  done < <("${PY[@]}" plan "$TMP/ft" "$size")
  ams="$(grep 'ams3' <<<"$names" | sort -u || true)"
  if [ "$(grep -c . <<<"$ams")" != "1" ]; then
    echo "ERROR: $d: expected exactly one ams3 client name, got: $(tr '\n' ' ' <<<"$ams")" >&2
    exit 1
  fi
  echo "$d rows=$nrows rgs=$nrg planned=$planned sentries=$(sort -u <<<"$names" | grep -c .) ams3=$ams" >&2
  printf '%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\n' "$d" "$rpath" "$size" "$etag" "$lastmod" \
    "$((L + 8))" "$fsha" "$nrows" "$nrg" "$planned" "$ams" >> "$out"
done
mv "$out" "$RECIPE_DIR/dates.tsv"
echo "wrote $(grep -vc '^#' "$RECIPE_DIR/dates.tsv") days"
awk -F'\t' '!/^#/{r+=$8; b+=$10+$6+8} END{printf "total_rows=%d planned_fetch_bytes=%d\n", r, b}' "$RECIPE_DIR/dates.tsv"
