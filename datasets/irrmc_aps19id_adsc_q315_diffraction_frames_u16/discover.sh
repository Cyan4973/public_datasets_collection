#!/usr/bin/env bash
# Documents how scripts/projects.tsv was resolved (2026-11-30). Not part of the
# download/build path. Writes only under $DISCOVER_DIR (default /tmp).
#
# 1. IRRMC search 'beamline=19-ID', 100 results per page, all pages; collect
#    every https://data.proteindiffraction.org/csgid/*.tar.bz2 link (CSGID
#    bzip2 tarballs only; MCSG tar.gz, SGC, JCSG, NYSGRC etc. are ignored),
#    byte-sorted (LC_ALL=C). 385 links on 2026-11-30.
# 2. Probe every third link (lines 1, 4, 7, ...: 129 projects) with one
#    458,752-byte range GET, enough to decode the first bzip2 block (tar
#    headers + the SMV header of the first .img member).
# 3. scripts/discover_pins.py keeps the exact detector regime (56 matches),
#    picks 40 evenly spaced, fetches nothing itself, and reads each chosen
#    project's DOI from its project page.
# The prefix_bytes / prefix_sha256 / frame_sha256 columns are filled from
# $DATA_DIR/filtered/<id>/realized_pins.tsv after the first full download.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
OUT="${DISCOVER_DIR:-/tmp/irrmc_aps19id_adsc_q315_discover}"
UA="openzl-public-datasets-acquisition/1.0"
mkdir -p "$OUT/pages" "$OUT/probes" "$OUT/project_pages"

for page in $(seq 1 20); do
  f="$OUT/pages/p$page.html"
  curl -fsS --max-time 300 --user-agent "$UA" -o "$f" \
    "https://proteindiffraction.org/search/?show=100&page=$page&q=beamline=19-ID"
  if ! grep -q 'href="/project/' "$f"; then rm -f "$f"; break; fi
done
grep -oh 'https\?://data.proteindiffraction.org/csgid/[^"]*\.tar\.bz2' "$OUT"/pages/*.html \
  | sed 's#^http:#https:#' | LC_ALL=C sort -u > "$OUT/csgid_urls.txt"
echo "csgid tar.bz2 links: $(wc -l < "$OUT/csgid_urls.txt")"

awk 'NR % 3 == 1' "$OUT/csgid_urls.txt" | while read -r url; do
  p="$(basename "$url" .tar.bz2)"
  [[ -s "$OUT/probes/$p.bin" ]] && continue
  curl -fsS --max-time 300 --user-agent "$UA" --range 0-458751 \
    --dump-header "$OUT/probes/$p.h" -o "$OUT/probes/$p.bin" "$url" || echo "probe failed: $p"
done

python3 "$RECIPE_DIR/scripts/discover_pins.py" --urls "$OUT/csgid_urls.txt" \
  --probe-dir "$OUT/probes" --out "$OUT/projects.pre.tsv"
tail -n +2 "$OUT/projects.pre.tsv" | cut -f1 | while read -r p; do
  [[ -s "$OUT/project_pages/$p.html" ]] || curl -fsS --max-time 300 --user-agent "$UA" \
    -o "$OUT/project_pages/$p.html" "https://proteindiffraction.org/project/$p/"
done
python3 "$RECIPE_DIR/scripts/discover_pins.py" --urls "$OUT/csgid_urls.txt" \
  --probe-dir "$OUT/probes" --pages-dir "$OUT/project_pages" --out "$OUT/projects.tsv"

# Compare with the committed pins, ignoring the post-download columns.
if diff <(cut -f1-14 "$OUT/projects.tsv") <(cut -f1-14 "$RECIPE_DIR/scripts/projects.tsv"); then
  echo "discovery reproduces scripts/projects.tsv"
else
  echo "discovery differs from scripts/projects.tsv (search results or archives changed)"
fi
