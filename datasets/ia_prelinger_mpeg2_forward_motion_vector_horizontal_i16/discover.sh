#!/usr/bin/env bash
# One-off resolver that produced sources.tsv (NOT part of download/build).
# Documents how the pinned file list was chosen; re-running it later can give
# a different list if archive.org metadata changes.
#
#  1. advancedsearch listing of collection:prelinger AND format:"MPEG2"
#     (1874 items on 2026-12-22) with identifier, licenseurl, item_size.
#  2. keep items whose licenseurl is exactly
#     http://creativecommons.org/licenses/publicdomain/ (1845; the 26 items
#     without a licenseurl, the 2 'publicdomain/prelinger/' and the 1
#     CC BY-NC-SA item are dropped) and whose total item_size is
#     <= 400,000,000 bytes (pre-filter: the MPEG-2 original is one file of the item).
#  3. /metadata/<id> for each: eligible = item licenseurl re-checked, exactly
#     one file with format 'MPEG2' and source 'original', 10,000,000 <= size
#     <= 160,000,000 bytes (whole films of roughly 0.4-6 minutes).
#  4. order eligible files by md5(identifier); drop a file whose MD5 equals an
#     already kept file; range-GET the first 256 KiB and require the pinned
#     encoder profile on every complete picture of the head (368x480,
#     29.97 fps, 3.5 Mbit/s, MP@ML interlaced 4:2:0, frame pictures only,
#     P f_codes (7,5,15,15), B f_codes (7,5,7,5)); keep files until the pinned
#     bytes reach TARGET_BYTES.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ID="ia_prelinger_mpeg2_forward_motion_vector_horizontal_i16"
WORK="${DISCOVER_WORK:-/tmp/autocollect/$ID/discover}"
TARGET_BYTES="${TARGET_BYTES:-3600000000}"
JOBS="${JOBS:-8}"
UA="openzl-public-datasets-prelinger-mpeg2-mv/1.0"
mkdir -p "$WORK/meta" "$WORK/head" "$WORK/verdict"
export WORK UA

LISTING_URL='https://archive.org/advancedsearch.php?q=collection%3Aprelinger+AND+format%3A%22MPEG2%22&fl%5B%5D=identifier&fl%5B%5D=licenseurl&fl%5B%5D=item_size&sort%5B%5D=identifier+asc&rows=5000&output=json'
if [ ! -s "$WORK/listing.json" ]; then
  curl -fsS --max-time 300 --retry 5 -A "$UA" -o "$WORK/listing.json.part" "$LISTING_URL"
  mv "$WORK/listing.json.part" "$WORK/listing.json"
fi
python3 -I -c '
import json, sys
d = json.load(open(sys.argv[1]))["response"]
pd = "http://creativecommons.org/licenses/publicdomain/"
docs = d["docs"]
keep = [x["identifier"] for x in docs if x.get("licenseurl") == pd and int(x.get("item_size") or 0) <= 400_000_000]
npd = sum(1 for x in docs if x.get("licenseurl") == pd)
print("numFound=%d public_domain=%d item_size_le_400MB=%d" % (d["numFound"], npd, len(keep)), file=sys.stderr)
print("\n".join(keep))' "$WORK/listing.json" > "$WORK/ids.txt"

fetch_meta() {
  local id="$1" out="$WORK/meta/$1.json"
  [ -s "$out" ] && return 0
  curl -fsS --max-time 120 --retry 5 --retry-delay 3 --retry-all-errors -A "$UA" -o "$out.part" "https://archive.org/metadata/$id" && mv "$out.part" "$out"
}
export -f fetch_meta
xargs -P "$JOBS" -I{} bash -c 'fetch_meta "$@"' _ {} < "$WORK/ids.txt"

python3 -I - "$WORK" > "$WORK/ranked.tsv" <<'PY'
import hashlib, json, re, sys
from pathlib import Path
work = Path(sys.argv[1])
pd = "http://creativecommons.org/licenses/publicdomain/"
rows = []
n = 0
for ident in (work / "ids.txt").read_text().split():
    m = json.loads((work / "meta" / f"{ident}.json").read_text())
    n += 1
    if (m.get("metadata") or {}).get("licenseurl") != pd:
        continue
    fs = [f for f in m.get("files", []) if f.get("format") == "MPEG2"]
    if len(fs) != 1 or fs[0].get("source") != "original":
        continue
    f = fs[0]
    size = int(f["size"])
    if not 10_000_000 <= size <= 160_000_000:
        continue
    md = m["metadata"]
    ym = re.search(r"(1[89]\d\d|20\d\d)", f"{md.get('year') or ''} {md.get('date') or ''}") or re.search(r"(1[89]\d\d)", ident)
    year = ym.group(1) if ym else "unknown"
    rows.append((hashlib.md5(ident.encode()).hexdigest(), ident, f["name"], str(size), f["md5"], year,
                 str(f.get("length") or "NA")))
rows.sort()
print(f"metadata={n} eligible={len(rows)} eligible_bytes={sum(int(r[3]) for r in rows)}", file=sys.stderr)
for r in rows:
    print("\t".join(r[1:]))
PY
echo "ranked=$(wc -l < "$WORK/ranked.tsv")"

: > "$WORK/kept.tsv"; : > "$WORK/dropped.tsv"
total=0
declare -A seen_md5=()
while IFS=$'\t' read -r ident fn size md5 year length; do
  [ "$total" -ge "$TARGET_BYTES" ] && break
  if [ -n "${seen_md5[$md5]:-}" ]; then
    printf '%s\tduplicate of %s\n' "$ident" "${seen_md5[$md5]}" >> "$WORK/dropped.tsv"; continue
  fi
  head="$WORK/head/$ident.bin"
  [ -s "$head" ] || curl -fsS -L --max-time 120 --retry 3 -A "$UA" -r 0-262143 -o "$head" "https://archive.org/download/$ident/$fn" \
    || { printf '%s\thead fetch failed\n' "$ident" >> "$WORK/dropped.tsv"; continue; }
  vfile="$WORK/verdict/$ident.txt"
  [ -s "$vfile" ] || python3 -I "$RECIPE_DIR/scripts/mpeg2_mv.py" "$head" profile > "$vfile"
  verdict="$(cat "$vfile")"
  if [ "$verdict" != "OK" ]; then
    printf '%s\t%s\n' "$ident" "$verdict" >> "$WORK/dropped.tsv"; continue
  fi
  seen_md5[$md5]="$ident"
  printf '%s\t%s\t%s\t%s\t%s\t%s\n' "$ident" "$fn" "$size" "$md5" "$year" "$length" >> "$WORK/kept.tsv"
  total=$((total + size))
done < "$WORK/ranked.tsv"

{ printf 'identifier\tfile\tsize_bytes\tmd5\tyear\tlength_seconds\n'; sort "$WORK/kept.tsv"; } > "$RECIPE_DIR/sources.tsv"
echo "kept=$(wc -l < "$WORK/kept.tsv") bytes=$total dropped=$(wc -l < "$WORK/dropped.tsv")"
cut -f2 "$WORK/dropped.tsv" | sed 's/[0-9][0-9]*/N/g' | sort | uniq -c | sort -rn | head -20
