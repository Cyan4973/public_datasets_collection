#!/usr/bin/env bash
# One-off resolver that produced sources.tsv (NOT part of download/build).
# Documents how the pinned file list was chosen. Re-running it later can give
# a different list if archive.org metadata changes.
#
#  1. advancedsearch listing of collection:universal_newsreels (611 items on
#     2026-12-20, 603 with an MPEG2 file).
#  2. /metadata/<id> for every item with an MPEG2 file.
#  3. eligible = exactly one file with format 'MPEG2' and source 'original',
#     size <= 150,000,000 bytes, item licenseurl present and equal to
#     http://creativecommons.org/licenses/publicdomain/ (or PD Mark 1.0), and
#     an identifier that starts with the release year 19xx (drops 6 undated or
#     compilation items such as Suspense_Story_sync and News_Review_of_1958).
#  4. order: group eligible files by identifier year, sort each year by
#     md5(identifier), then take years round-robin (1932, 1933, ... 1967,
#     1932, ...) so the selection is spread over the whole 1932-1967 span.
#  5. walk that order; for each file range-GET the first 256 KiB and require
#     an MPEG-2 program stream whose video is MP@ML 720x480, aspect code 2,
#     frame_rate_code 4, 4:2:0 interlaced, frame pictures, 30 slices per
#     picture, quantiser_scale_code in 1..31.  Keep files until the pinned
#     bytes reach TARGET_BYTES.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$REPO_ROOT/staging/internetarchive_universal_newsreels_mpeg2_slice_quantiser_scale_u8"
WORK="${DISCOVER_WORK:-/tmp/autocollect/internetarchive_universal_newsreels_mpeg2_slice_quantiser_scale_u8/discover}"
TARGET_BYTES="${TARGET_BYTES:-4400000000}"
JOBS="${JOBS:-6}"
UA="openzl-public-datasets-universal-newsreels-mpeg2/1.0"
mkdir -p "$WORK/meta" "$WORK/head"
export WORK UA

LISTING_URL='https://archive.org/advancedsearch.php?q=collection%3Auniversal_newsreels&fl%5B%5D=identifier&fl%5B%5D=date&fl%5B%5D=item_size&fl%5B%5D=licenseurl&fl%5B%5D=format&sort%5B%5D=identifier+asc&rows=5000&output=json'
if [ ! -s "$WORK/listing.json" ]; then
  curl -fsS --max-time 300 --retry 5 -A "$UA" -o "$WORK/listing.json.part" "$LISTING_URL"
  mv "$WORK/listing.json.part" "$WORK/listing.json"
fi
python3 -I -c '
import json, sys
d = json.load(open(sys.argv[1]))["response"]
print("numFound=%d" % d["numFound"], file=sys.stderr)
for x in d["docs"]:
    if "MPEG2" in (x.get("format") or []):
        print(x["identifier"])' "$WORK/listing.json" > "$WORK/ids.txt"
echo "items_with_mpeg2=$(wc -l < "$WORK/ids.txt")"

fetch_meta() {
  local id="$1" out="$WORK/meta/$1.json"
  [ -s "$out" ] && return 0
  curl -fsS --max-time 120 --retry 5 --retry-delay 3 --retry-all-errors -A "$UA" -o "$out.part" "https://archive.org/metadata/$id" && mv "$out.part" "$out"
}
export -f fetch_meta
xargs -P "$JOBS" -I{} bash -c 'fetch_meta "$@"' _ {} < "$WORK/ids.txt"

python3 -I - "$WORK" > "$WORK/ranked.tsv" <<'PY'
import hashlib, json, re, sys
from collections import defaultdict
from pathlib import Path
work = Path(sys.argv[1])
ok_lic = ("http://creativecommons.org/licenses/publicdomain/", "http://creativecommons.org/publicdomain/mark/1.0/")
by_year = defaultdict(list)
n_all = n_el = 0
for ident in (work / "ids.txt").read_text().split():
    m = json.loads((work / "meta" / f"{ident}.json").read_text())
    n_all += 1
    fs = [f for f in m["files"] if f.get("format") == "MPEG2"]
    if len(fs) != 1 or fs[0].get("source") != "original":
        continue
    f = fs[0]
    lic = m["metadata"].get("licenseurl") or ""
    ym = re.match(r"^(19[2-6]\d)", ident)
    if lic not in ok_lic or not ym or int(f["size"]) > 150_000_000:
        continue
    n_el += 1
    by_year[ym.group(1)].append((hashlib.md5(ident.encode()).hexdigest(), ident, f["name"], f["size"], f["md5"],
                                 str(m["metadata"].get("date", "")), lic, str(f.get("length", ""))))
print(f"metadata={n_all} eligible={n_el} years={len(by_year)}", file=sys.stderr)
for y in by_year:
    by_year[y].sort()
years = sorted(by_year)
rnd = 0
while any(by_year.values()):
    for y in years:
        if by_year[y]:
            r = by_year[y].pop(0)
            print("\t".join([r[1], r[2], r[3], r[4], y, r[5], r[6], r[7], str(rnd)]))
    rnd += 1
PY
echo "ranked=$(wc -l < "$WORK/ranked.tsv")"

# Walk the ranked list, probing heads lazily, until TARGET_BYTES is reached.
: > "$WORK/kept.tsv"; : > "$WORK/dropped.tsv"
total=0
while IFS=$'\t' read -r ident fn size md5 year date lic length rnd; do
  if [ $((total + size)) -gt "$TARGET_BYTES" ]; then
    continue
  fi
  head="$WORK/head/$ident.bin"
  [ -s "$head" ] || curl -fsS -L --max-time 120 --retry 3 -A "$UA" -r 0-262143 -o "$head" "https://archive.org/download/$ident/$fn" || { printf '%s\thead fetch failed\n' "$ident" >> "$WORK/dropped.tsv"; continue; }
  verdict="$(python3 -I "$RECIPE_DIR/scripts/mpeg2_slices.py" "$head" profile)"
  if [ "$verdict" != "OK" ]; then
    printf '%s\t%s\n' "$ident" "$verdict" >> "$WORK/dropped.tsv"
    continue
  fi
  printf '%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\n' "$ident" "$fn" "$size" "$md5" "$year" "$date" "$lic" "$length" >> "$WORK/kept.tsv"
  total=$((total + size))
done < "$WORK/ranked.tsv"

{ printf 'identifier\tfile\tsize_bytes\tmd5\tyear\tdate\tlicenseurl\tlength_seconds\n'; sort "$WORK/kept.tsv"; } > "$RECIPE_DIR/sources.tsv"
echo "kept=$(wc -l < "$WORK/kept.tsv") bytes=$total dropped=$(wc -l < "$WORK/dropped.tsv")"
cat "$WORK/dropped.tsv"
