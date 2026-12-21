#!/usr/bin/env bash
# Documents (and can re-run) how sources.tsv was resolved. NOT part of the
# download/build path; download.sh reads the committed sources.tsv only.
#
# 1. List every subject directory under sourcedata/ at the pinned revision with
#    the HF tree API (recursive, per subject, following Link-header cursors).
#    The repo-level ?blobs=true sibling list is truncated at 100,000 entries
#    (it stops inside sourcedata/H06), so it cannot be used for discovery.
# 2. Keep plain Walk trials (WalkNN.c3d / walkNN.c3d); drop Static*, *_cyclicfill,
#    *_splinefill and oddly named exports.
# 3. Range-read the first 16 KiB of each kept trial and parse the C3D header
#    and parameter section (scripts/c3d.py header-probe): keep float-format
#    files with POINT:SCALE = -0.01, POINT:RATE = 200 and only unlabelled
#    ('*N') POINT:LABELS.
# 4. Deterministic subset: scripts/c3d.py select (see README).
#
# Usage: bash discover.sh <scratch_dir>
set -euo pipefail
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
OUT="${1:?usage: discover.sh <scratch_dir>}"
REV="48478107212aaa6f608ca19ec4d944cfed7e139a"
REPO="hudsonburke/rat-hindlimb-mocap"
API="https://huggingface.co/api/datasets/$REPO/tree/$REV"
RES="https://huggingface.co/datasets/$REPO/resolve/$REV"
mkdir -p "$OUT/tree" "$OUT/hdr"

curl -sfL --max-time 120 -o "$OUT/tree/_top.json" "$API/sourcedata"
python3 -I -c '
import json,sys
for e in json.load(open(sys.argv[1])):
    if e["type"]=="directory": print(e["path"].split("/",1)[1])
' "$OUT/tree/_top.json" > "$OUT/subjects.txt"

while read -r subj; do
  f="$OUT/tree/$subj.json"
  [ -s "$f" ] && continue
  url="$API/sourcedata/$subj?recursive=true"
  page=0
  : > "$f.tmp"
  while [ -n "$url" ]; do
    curl -sfL --max-time 120 -D "$OUT/tree/_hdr" -o "$OUT/tree/_page" "$url"
    cat "$OUT/tree/_page" >> "$f.tmp"; echo >> "$f.tmp"
    url="$(grep -i '^link:' "$OUT/tree/_hdr" | sed -n 's/.*<\([^>]*\)>; *rel="next".*/\1/p' | tr -d '\r' || true)"
    page=$((page+1))
  done
  mv "$f.tmp" "$f"
  echo "listed $subj pages=$page"
done < "$OUT/subjects.txt"

python3 -I "$RECIPE_DIR/scripts/c3d.py" list-walk "$OUT/tree" > "$OUT/walk_all.tsv"
echo "walk trials: $(($(wc -l < "$OUT/walk_all.tsv") - 1))"

# Header range reads (16 KiB), 8 in parallel.
tail -n +2 "$OUT/walk_all.tsv" | cut -f1 | while read -r p; do
  key="$(echo "$p" | tr '/ ' '__')"
  [ -s "$OUT/hdr/$key" ] && continue
  printf '%s\t%s\n' "$RES/$(echo "$p" | sed 's/ /%20/g')" "$OUT/hdr/$key"
done | xargs -P 8 -L 1 sh -c 'curl -sfL --max-time 120 -r 0-16383 -o "$1.tmp" "$0" && mv "$1.tmp" "$1" || echo "hdr_fail $0" >&2'

python3 -I "$RECIPE_DIR/scripts/c3d.py" header-probe "$OUT/walk_all.tsv" "$OUT/hdr" > "$OUT/walk_probe.tsv"

# ~14% of trials have a parameter section longer than 16 KiB (up to 44 blocks):
# re-read those with 32 KiB and re-probe.
awk -F'\t' '$4 ~ /^err:parameter section needs/ {print $1}' "$OUT/walk_probe.tsv" | while read -r p; do
  key="$(echo "$p" | tr '/ ' '__')"
  printf '%s\t%s\n' "$RES/$(echo "$p" | sed 's/ /%20/g')" "$OUT/hdr/$key"
done | xargs -P 8 -L 1 sh -c 'curl -sfL --max-time 120 -r 0-32767 -o "$1.tmp" "$0" && mv "$1.tmp" "$1" || echo "hdr_fail $0" >&2'
python3 -I "$RECIPE_DIR/scripts/c3d.py" header-probe "$OUT/walk_all.tsv" "$OUT/hdr" > "$OUT/walk_probe.tsv"
echo "probe table: $OUT/walk_probe.tsv"
