#!/usr/bin/env bash
# Documents how selection.tsv was resolved. NOT part of download/build: the
# committed selection.tsv pins every key, size and ETag (MD5). Re-running this
# against the (not-updated) bucket must reproduce selection.tsv byte for byte.
#
#   bash discover.sh [WORK_DIR]      # writes WORK_DIR/selection.tsv
#
# 1. List the sequence directories of part1/Images, part2/Images and
#    part3/Images (S3 ListObjectsV2 with delimiter '/', continuation tokens).
# 2. Sort the 4,154 prefixes (part, then sequence hash) and take the centre of
#    each of 72 equal blocks: index = ((2i+1)*4154) // 144, i = 0..71.
# 3. List every selected directory's keys (paged), keep the *.png keys, sort
#    them by name (name = capture timestamp in ns + sequence hash) and pick the
#    middle frame, index n // 2.
# 4. Range-fetch the first 33 bytes of the picked PNG and require IHDR
#    2448x2048, bit depth 8, colour type 0, non-interlaced.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
WORK="${1:-${TMPDIR:-/tmp}/aot_discover}"
BUCKET="https://airborne-obj-detection-challenge-training.s3.amazonaws.com"
AOT="python3 -I $RECIPE_DIR/scripts/aot.py"
N_SELECT=72
mkdir -p "$WORK/pages"

fetch() { curl -fsS --retry 5 --retry-delay 3 --retry-all-errors --max-time 120 -o "$2" "$1"; }

list_all() {  # $1 = query without token, $2 = page file stem; prints page paths
  local q="$1" stem="$2" tok="" n=0
  while :; do
    local f="$WORK/pages/${stem}.$n.xml" url="$BUCKET/?$q"
    [ -n "$tok" ] && url="$url&continuation-token=$tok"
    fetch "$url" "$f"
    echo "$f"
    tok="$($AOT token "$f")"
    [ -z "$tok" ] && break
    n=$((n + 1))
  done
}

: > "$WORK/prefixes.txt"
for part in part1 part2 part3; do
  pages=$(list_all "list-type=2&delimiter=/&prefix=$part/Images/" "$part")
  # shellcheck disable=SC2086
  $AOT prefixes $pages >> "$WORK/prefixes.txt"
done
LC_ALL=C sort -u "$WORK/prefixes.txt" -o "$WORK/prefixes.txt"
total=$(wc -l < "$WORK/prefixes.txt")
echo "sequence_directories=$total" >&2
for part in part1 part2 part3; do
  echo "  $part: $(grep -c "^$part/" "$WORK/prefixes.txt")" >&2
done

out="$WORK/selection.tsv"
printf 'ordinal\tglobal_index\tpart\tsequence_id\tframes_in_sequence\tmiddle_index\tkey\tsize_bytes\tetag_md5\n' > "$out"
ord=0
for gi in $($AOT select "$total" "$N_SELECT"); do
  prefix=$(sed -n "$((gi + 1))p" "$WORK/prefixes.txt")
  part=${prefix%%/*}
  seq=$(basename "$prefix")
  pages=$(list_all "list-type=2&prefix=$prefix" "seq_$seq")
  # shellcheck disable=SC2086
  $AOT keys $pages | awk -F'\t' '$1 ~ /\.png$/' | LC_ALL=C sort > "$WORK/keys_$seq.tsv"
  n=$(wc -l < "$WORK/keys_$seq.tsv")
  mid=$((n / 2))
  IFS=$'\t' read -r key size etag < <(sed -n "$((mid + 1))p" "$WORK/keys_$seq.tsv")
  curl -fsS --max-time 60 -r 0-32 -o "$WORK/head.bin" "$BUCKET/$key"
  python3 -I -c '
import struct, sys
d = open(sys.argv[1], "rb").read()
assert d[:8] == b"\x89PNG\r\n\x1a\n" and d[12:16] == b"IHDR", "not PNG"
ihdr = struct.unpack(">IIBBBBB", d[16:29])
assert ihdr == (2448, 2048, 8, 0, 0, 0, 0), ihdr
' "$WORK/head.bin"
  printf '%d\t%d\t%s\t%s\t%d\t%d\t%s\t%s\t%s\n' "$ord" "$gi" "$part" "$seq" "$n" "$mid" "$key" "$size" "$etag" >> "$out"
  echo "selected $ord gi=$gi $key frames=$n size=$size" >&2
  ord=$((ord + 1))
done
$AOT check-selection "$out" >&2
echo "$out"
