#!/usr/bin/env bash
# Discovery (run once by the recipe author; download.sh does NOT call it).
# Resolves the pinned member table members.tsv from the live DSEC server using
# only small range requests:
#   1. suffix range GET of the last 4 KiB of every <seq>_disparity_event.zip
#      (gives total size via Content-Range and the EOCD record),
#   2. exact range GET of the central directory,
#   3. selection of PER_SEQ evenly spaced PNG members in filename order,
#   4. 30-byte+name range GET of each selected local file header, so the exact
#      [local header .. end of compressed data] byte range can be pinned.
# Usage: bash discover.sh [OUT_TSV] [SCRATCH_DIR]
set -euo pipefail
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
OUT_TSV="${1:-$RECIPE_DIR/members.tsv}"
SCRATCH="${2:-${TMPDIR:-/tmp}/autocollect/dsec_lidar_gt_event_disparity_u16/discover}"
PER_SEQ="${PER_SEQ:-16}"
BASE="https://download.ifi.uzh.ch/rpg/DSEC/train"
UA="openzl-public-datasets-dsec-disparity/1.0"
PY="python3 -I $RECIPE_DIR/scripts/dsec_zip.py"
mkdir -p "$SCRATCH"

SEQS="$(sed -nE 's/^SEQUENCES=\((.*)\)$/\1/p' "$RECIPE_DIR/sequences.txt" 2>/dev/null || true)"
[ -n "$SEQS" ] || SEQS="$(grep -vE '^\s*(#|$)' "$RECIPE_DIR/sequences.txt")"

ccurl() { curl --fail --silent --show-error --location --retry 5 --retry-delay 3 --retry-all-errors \
               --max-time 120 --user-agent "$UA" "$@"; }

printf '#seq\tmember\tzip_bytes\tzip_last_modified\tlocal_header_offset\trange_start\trange_end\tcompressed_size\tuncompressed_size\tcrc32\tgp_flags\tmethod\tpng_members_in_zip\tmember_rank\n' > "$OUT_TSV.part"
for seq in $SEQS; do
  url="$BASE/$seq/${seq}_disparity_event.zip"
  d="$SCRATCH/$seq"; mkdir -p "$d"
  ccurl --range -4096 --dump-header "$d/tail.h" -o "$d/tail.bin" "$url"
  total="$(tr -d '\r' < "$d/tail.h" | sed -nE 's#^[Cc]ontent-[Rr]ange: bytes [0-9]+-[0-9]+/([0-9]+)#\1#p' | tail -1)"
  lastmod="$(tr -d '\r' < "$d/tail.h" | sed -nE 's#^[Ll]ast-[Mm]odified: (.*)#\1#p' | tail -1 | tr ' ' '_')"
  [ -n "$total" ] || { echo "no Content-Range for $url" >&2; exit 1; }
  read -r a b c < <($PY eocd "$d/tail.bin" "$total")
  if [ "$a" = "zip64_locator" ]; then
    ccurl --range "$b-$((b + 55))" -o "$d/eocd64.bin" "$url"
    read -r a b c < <($PY eocd64 "$d/eocd64.bin")
  fi
  cd_off="$a"; cd_size="$b"
  ccurl --range "$cd_off-$((cd_off + cd_size - 1))" -o "$d/cd.bin" "$url"
  [ "$(wc -c < "$d/cd.bin")" -eq "$cd_size" ] || { echo "short CD for $seq" >&2; exit 1; }
  $PY select "$d/cd.bin" "$seq" "$PER_SEQ" > "$d/selected.tsv"
  while IFS=$'\t' read -r s name lho csize usize crc flags method nlen npng rank; do
    ccurl --range "$lho-$((lho + 29 + nlen))" -o "$d/lh.bin" "$url"
    read -r rel lnlen lxlen lflags lmethod < <($PY pin "$d/lh.bin" "$name")
    [ "$lmethod" = "$method" ] || { echo "method mismatch $seq/$name" >&2; exit 1; }
    start="$lho"; end=$((lho + rel + csize - 1))
    printf '%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\n' \
      "$s" "$name" "$total" "$lastmod" "$lho" "$start" "$end" "$csize" "$usize" "$crc" "$flags" "$method" "$npng" "$rank" >> "$OUT_TSV.part"
    sleep 0.2
  done < "$d/selected.tsv"
  echo "$seq total=$total cd_size=$cd_size selected=$(wc -l < "$d/selected.tsv")" >&2
  sleep 0.5
done
mv "$OUT_TSV.part" "$OUT_TSV"
echo "wrote $OUT_TSV rows=$(($(wc -l < "$OUT_TSV") - 1))" >&2
