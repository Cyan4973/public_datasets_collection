#!/usr/bin/env bash
# Documents (and can regenerate) how sources.tsv was resolved.  Not run by
# download.sh; it only makes metadata requests (directory listings and HEAD).
#
# Rule:
#   1. List https://www.ncei.noaa.gov/data/oceans/jason2/gdr_d/gdr/cycleNNN/
#      for NNN = 001..303 (the original reference-mission repeat orbit; the
#      interleaved-orbit cycles 305-327 and the long-repeat/geodetic 5xx/6xx
#      cycles are excluded).  The gdr_d/gdr/ tree holds only GDR-D files
#      (JA2_GPN_2PdP*); any other JA2_*.nc name in a listing is fatal.  (The
#      sibling tree gdr/gdr/ mixes GDR-D and GDR-F files and is not used.)
#   2. Candidate cycles: complete cycles, i.e. exactly one file for each pass
#      001..254.
#   3. Take N_CYCLES = 3 of them at indices round(k * (N-1) / 2), k = 0..2
#      (first, middle and last complete cycle) and keep all 254 passes of each.
#   4. HEAD each selected file (Content-Length, ETag, Last-Modified).
# Output: sources.tsv next to this script.  The sha256_header/sha256_range
# columns are "-" here; they are filled from the first verified download
# (downloads/<id>/observed.tsv), see README.
set -euo pipefail
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
BASE="https://www.ncei.noaa.gov/data/oceans/jason2/gdr_d/gdr"
WORK="${TMPDIR:-/tmp}/jason2_gdrd_discover.$$"
mkdir -p "$WORK/lists"
trap 'rm -rf "$WORK"' EXIT
for n in $(seq 1 303); do
  c="$(printf '%03d' "$n")"
  curl -fsS --retry 5 --retry-delay 5 --retry-all-errors --max-time 120 "$BASE/cycle$c/" > "$WORK/lists/$c.html" \
    || { echo "FATAL: listing failed for cycle $c (a missing listing would shift the selection)" >&2; exit 1; }
done
python3 -I "$RECIPE_DIR/scripts/jason2_range.py" discover-select --lists "$WORK/lists" > "$WORK/selected.tsv"
printf 'cycle\tpass\tfilename\tsize\tetag\tlast_modified\tsha256_header\tsha256_range\n' > "$WORK/sources.tsv"
while IFS=$'\t' read -r cycle pass fn; do
  url="$BASE/cycle$cycle/$fn"
  curl -fsSIL --retry 5 --retry-delay 5 --retry-all-errors --max-time 60 "$url" | tr -d '\r' > "$WORK/head.txt"
  size="$(awk 'tolower($1)=="content-length:"{v=$2} END{print v}' "$WORK/head.txt")"
  etag="$(awk 'tolower($1)=="etag:"{v=$2} END{print v}' "$WORK/head.txt" | tr -d '"')"
  lm="$(grep -i '^last-modified:' "$WORK/head.txt" | tail -1 | cut -d' ' -f2-)"
  [ -n "$size" ] && [ -n "$lm" ] || { echo "HEAD incomplete for $fn" >&2; exit 1; }
  printf '%s\t%s\t%s\t%s\t%s\t%s\t-\t-\n' "$cycle" "$pass" "$fn" "$size" "$etag" "$lm" >> "$WORK/sources.tsv"
done < "$WORK/selected.tsv"
cp "$WORK/sources.tsv" "$RECIPE_DIR/sources.tsv"
echo "wrote $RECIPE_DIR/sources.tsv ($(($(wc -l < "$RECIPE_DIR/sources.tsv") - 1)) files)" >&2
