#!/usr/bin/env bash
# Documents how sources.tsv was resolved (2026-12-23). Metadata only: fetches
# the published md5 list and HEADs each selected zone file for its size.
# Usage: bash discover.sh > /tmp/sources.tsv   (not run by the pipeline)
set -euo pipefail
BASE="https://vizier.cfa.harvard.edu/ftp/cats/I/322A/UCAC4/u4b"
tmp="$(mktemp)"
trap 'rm -f "$tmp"' EXIT
curl -fsSL --max-time 60 -o "$tmp" "$BASE/md5sum.txt"
printf 'zone\tfile\tsize_bytes\tstar_count\tmd5\n'
for z in $(seq 5 9 896); do
  f="$(printf 'z%03d' "$z")"
  size="$(curl -fsSI --max-time 30 "$BASE/$f" | tr -d '\r' | awk -F': ' 'tolower($1)=="content-length"{print $2}')"
  md5="$(awk -v n="*$f" '$2==n{print $1}' "$tmp")"
  [ -n "$size" ] && [ -n "$md5" ] && [ $((size % 78)) -eq 0 ] || { echo "bad entry $f" >&2; exit 1; }
  printf '%d\t%s\t%d\t%d\t%s\n' "$z" "$f" "$size" $((size / 78)) "$md5"
done
