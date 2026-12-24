#!/usr/bin/env bash
# Authoring-time helper (directory listings and HEAD requests only): list the
# THEMIS SSL tha/l1/fbk year directories 2007-2024, select every third calendar
# day counted from 2007-08-01 (day offset % 3 == 0) through 2024-12-31 among the
# listed tha_l1_fbk_YYYYMMDD_v01.cdf files, and HEAD each one for its exact
# size, Apache ETag and Last-Modified. Writes sources.tsv with sha256 '-'
# (filled from download_inventory.json after the first download).
# download.sh does NOT run this; it uses the committed sources.tsv.
# Usage: bash discover.sh [OUT]
set -euo pipefail
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
OUT="${1:-$RECIPE_DIR/sources.tsv}"
BASE="https://themis.ssl.berkeley.edu/data/themis/tha/l1/fbk"
UA="openzl-public-datasets-themis-fbk/1.0"
WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT
for y in $(seq 2007 2024); do
  curl -fsS --max-time 120 --retry 3 -A "$UA" "$BASE/$y/" < /dev/null \
    | grep -o "tha_l1_fbk_${y}[0-9]\{4\}_v01\.cdf\"" | tr -d '"' | sort -u
done > "$WORK/listed.txt"
python3 -I - "$WORK/listed.txt" > "$WORK/selected.txt" <<'PY'
import datetime, sys
base, end = datetime.date(2007, 8, 1), datetime.date(2024, 12, 31)
for line in open(sys.argv[1]):
    d = line.strip()[11:19]
    dt = datetime.date(int(d[:4]), int(d[4:6]), int(d[6:]))
    if base <= dt <= end and (dt - base).days % 3 == 0:
        print(d)
PY
head_one() {
  local d="$1" h
  h="$(curl -sS -I --max-time 60 --retry 3 -A "$UA" "$BASE/${d:0:4}/tha_l1_fbk_${d}_v01.cdf" < /dev/null | tr -d '\r')"
  [ "$(echo "$h" | head -n 1 | cut -d' ' -f2)" = 200 ] || { echo "HEAD $d failed" >&2; return 1; }
  printf '%s\t%s\t%s\t%s\t-\n' "$d" \
    "$(echo "$h" | grep -i '^content-length:' | tail -n 1 | cut -d' ' -f2)" \
    "$(echo "$h" | grep -i '^etag:' | tail -n 1 | cut -d' ' -f2- | tr -d '"')" \
    "$(echo "$h" | grep -i '^last-modified:' | tail -n 1 | cut -d' ' -f2-)"
}
export -f head_one
export BASE UA
xargs -a "$WORK/selected.txt" -P 12 -I{} bash -c 'head_one "$@"' _ {} > "$WORK/rows.tsv"
[ "$(wc -l < "$WORK/rows.tsv")" = "$(wc -l < "$WORK/selected.txt")" ] || { echo "missing HEAD rows" >&2; exit 1; }
{ printf 'date\tsize_bytes\tetag\tlast_modified\tsha256\n'; sort "$WORK/rows.tsv"; } > "$OUT"
echo "selected $(wc -l < "$WORK/selected.txt") days, $(awk -F'\t' 'NR>1{s+=$2} END{print s}' "$OUT") bytes"
sha256sum "$OUT"
