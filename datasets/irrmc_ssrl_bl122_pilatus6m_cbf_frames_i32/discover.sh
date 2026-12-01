#!/usr/bin/env bash
# Documents how scripts/projects.tsv was resolved (2026-11-30). Not part of the
# download/build path. Writes only under $DISCOVER_DIR (default /tmp).
#
# 1. IRRMC search 'beamline=BL12-2', 100 results per page, all pages (one page,
#    82 projects on 2026-11-30); collect every
#    https://data.proteindiffraction.org/jcsg/*.tz|*.tar.gz link (JCSG only;
#    'other', 'pandda1' and 'ssgcid' packaging is ignored), byte-sorted
#    (LC_ALL=C). 52 links on 2026-11-30.
# 2. Probe every link with one 262,144-byte range GET: enough to inflate the
#    tar headers and the CBF text header of the first .cbf member.
# 3. scripts/discover_pins.py keeps every project whose first .cbf header
#    matches the exact regime (29 of 52: 10 are 2009 MarCCD .mccd archives,
#    2 are PILATUS 6M S/N 60-0113, 11 are S/N 60-0101 with a blank
#    Trim_directory line), fetches nothing itself, and reads each kept
#    project's DOI from its project page.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
OUT="${DISCOVER_DIR:-/tmp/irrmc_ssrl_bl122_pilatus6m_discover}"
UA="openzl-public-datasets-acquisition/1.0"
mkdir -p "$OUT/pages" "$OUT/probes" "$OUT/project_pages"

for page in $(seq 1 20); do
  f="$OUT/pages/p$page.html"
  curl -fsS --max-time 300 --user-agent "$UA" -o "$f" \
    "https://proteindiffraction.org/search/?show=100&page=$page&q=beamline%3DBL12-2" || { rm -f "$f"; break; }
  if ! grep -q 'href="/project/' "$f"; then rm -f "$f"; break; fi
done
grep -oh 'https\?://data.proteindiffraction.org/jcsg/[^"]*\.\(tz\|tar\.gz\)' "$OUT"/pages/*.html \
  | sed 's#^http:#https:#' | LC_ALL=C sort -u > "$OUT/jcsg_urls.txt"
echo "jcsg links: $(wc -l < "$OUT/jcsg_urls.txt")"

while read -r url; do
  p="$(basename "$url")"; p="${p%.tz}"; p="${p%.tar.gz}"
  [[ -s "$OUT/probes/$p.bin" ]] && continue
  curl -fsS --max-time 300 --user-agent "$UA" --range 0-262143 \
    --dump-header "$OUT/probes/$p.h" -o "$OUT/probes/$p.bin" "$url" || echo "probe failed: $p"
done < "$OUT/jcsg_urls.txt"

python3 -I "$RECIPE_DIR/scripts/discover_pins.py" --urls "$OUT/jcsg_urls.txt" \
  --probe-dir "$OUT/probes" --out "$OUT/projects.pre.tsv"
tail -n +2 "$OUT/projects.pre.tsv" | cut -f1 | while read -r p; do
  [[ -s "$OUT/project_pages/$p.html" ]] || curl -fsS --max-time 300 --user-agent "$UA" \
    -o "$OUT/project_pages/$p.html" "https://proteindiffraction.org/project/$p/"
done
python3 -I "$RECIPE_DIR/scripts/discover_pins.py" --urls "$OUT/jcsg_urls.txt" \
  --probe-dir "$OUT/probes" --pages-dir "$OUT/project_pages" --out "$OUT/projects.tsv"

if diff "$OUT/projects.tsv" "$RECIPE_DIR/scripts/projects.tsv"; then
  echo "discovery reproduces scripts/projects.tsv"
else
  echo "discovery differs from scripts/projects.tsv (search results or archives changed)"
fi
