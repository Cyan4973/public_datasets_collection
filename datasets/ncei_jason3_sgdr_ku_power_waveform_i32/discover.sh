#!/usr/bin/env bash
# Documents (and can regenerate) how sources.tsv was resolved.  Not run by
# download.sh; it needs only small metadata requests (directory listings,
# HEAD, and two short HTTP range reads per selected file).
#
# Rule:
#   1. List https://www.ncei.noaa.gov/data/oceans/jason3/gdr_g/s_gdr/cycleNNN/
#      for every cycle directory.
#   2. Candidate cycles: complete cycles (254 pass files) with cycle >= 614
#      (earlier 6xx cycles carry "Processing Pilot=7.1.0", 5xx cycles are
#      "Processing Baseline G v1.00"; see README).
#   3. Take 24 of them at evenly spaced indices round(k * (N-1) / 23),
#      k = 0..23, and in the k-th chosen cycle pass number 1 + (53 k mod 254)
#      (53 is odd, so ascending and descending passes alternate and the
#      ground tracks spread around the globe).
#   4. HEAD each file (size, ETag, Last-Modified) and range-read the first
#      1 MiB plus the last 256 KiB to record the power_waveform row count and
#      the product-version attributes.
# Output: sources.tsv next to this script (sha256 column set to "-"; it is
# filled from the first verified download, see README).
set -euo pipefail
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
BASE="https://www.ncei.noaa.gov/data/oceans/jason3/gdr_g/s_gdr"
WORK="${TMPDIR:-/tmp}/jason3_sgdr_discover.$$"
mkdir -p "$WORK/lists"
trap 'rm -rf "$WORK"' EXIT
curl -fsS --max-time 120 "$BASE/" > "$WORK/root.html"
for c in $(grep -oE 'cycle[0-9]{3}/' "$WORK/root.html" | sort -u | tr -dc '0-9\n'); do
  curl -fsS --max-time 120 "$BASE/cycle$c/" > "$WORK/lists/$c.html"
done
python3 -I "$RECIPE_DIR/scripts/jason3_wf.py" discover-select --lists "$WORK/lists" > "$WORK/selected.tsv"
printf 'cycle\tpass\tfilename\tsize\tetag\tlast_modified\tn_rows\tsha256\n' > "$WORK/sources.tsv"
while IFS=$'\t' read -r cycle pass fn; do
  url="$BASE/cycle$cycle/$fn"
  curl -fsS --max-time 60 -I "$url" | tr -d '\r' > "$WORK/head.txt"
  size="$(awk 'tolower($1)=="content-length:"{print $2}' "$WORK/head.txt" | tail -1)"
  etag="$(awk 'tolower($1)=="etag:"{print $2}' "$WORK/head.txt" | tail -1 | tr -d '"')"
  lm="$(grep -i '^last-modified:' "$WORK/head.txt" | tail -1 | cut -d' ' -f2-)"
  curl -fsS --max-time 120 -r 0-1048575 -o "$WORK/h.bin" "$url"
  curl -fsS --max-time 120 -r $((size - 262144))-$((size - 1)) -o "$WORK/t.bin" "$url"
  rows="$(python3 -I "$RECIPE_DIR/scripts/jason3_wf.py" discover-probe --head "$WORK/h.bin" --tail "$WORK/t.bin" --size "$size" --cycle "$cycle" --pass "$pass")"
  printf '%s\t%s\t%s\t%s\t%s\t%s\t%s\t-\n' "$cycle" "$pass" "$fn" "$size" "$etag" "$lm" "$rows" >> "$WORK/sources.tsv"
  echo "resolved cycle=$cycle pass=$pass size=$size rows=$rows" >&2
done < "$WORK/selected.tsv"
cp "$WORK/sources.tsv" "$RECIPE_DIR/sources.tsv"
echo "wrote $RECIPE_DIR/sources.tsv" >&2
