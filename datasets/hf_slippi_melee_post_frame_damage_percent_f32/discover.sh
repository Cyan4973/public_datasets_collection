#!/usr/bin/env bash
# Metadata-only discovery: list every .slp file of the pinned HF revision via
# the paged tree API (1,000 entries per page, Link-header cursor), then select
# the replays pinned in sources.tsv with scripts/select_replays.py (midpoints
# between the accepted stick-X picks; disjoint from them by construction and
# by assertion against excluded_stick_x_sources.tsv).
# Usage: bash discover.sh <work_dir>   (writes pages + sources.tsv into work_dir)
# The committed sources.tsv was produced by this script on 2026-12-22.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
WORK="${1:?usage: discover.sh <work_dir>}"
REPO="erickfm/slippi-public-dataset-v3.7"
REVISION="c82be5f6e43f3388555cfe0cf8652580601f396d"
API="https://huggingface.co/api/datasets/$REPO/tree/$REVISION"
mkdir -p "$WORK/pages"

list_dir() {  # path prefix
  local path="$1" url="$API/$1" n=0 tag
  tag="$(echo "$path" | tr '/' '_')"
  while [[ -n "$url" ]]; do
    local out="$WORK/pages/${tag}.$(printf %04d "$n").json"
    if [[ ! -s "$out" ]]; then
      curl --globoff -fsSL --retry 5 --retry-delay 5 --max-time 120 -D "$out.hdr" -o "$out" "$url"
    fi
    url="$(grep -i '^link:' "$out.hdr" | sed -n 's/.*<\([^>]*\)>; *rel="next".*/\1/p' | tr -d '\r' || true)"
    n=$((n + 1))
  done
}

curl --globoff -fsSL --max-time 120 "$API" -o "$WORK/root.json"
for dir in $(python3 -I -c 'import json,sys; [print(e["path"]) for e in json.load(open(sys.argv[1])) if e["type"]=="directory"]' "$WORK/root.json"); do
  list_dir "$dir"
  for sub in $(python3 -I -c 'import json,sys,glob
for f in sorted(glob.glob(sys.argv[1])):
    [print(e["path"]) for e in json.load(open(f)) if e["type"]=="directory"]' "$WORK/pages/${dir}.*.json"); do
    list_dir "$sub"
  done
done
python3 -I "$RECIPE_DIR/scripts/select_replays.py" --pages "$WORK/pages" --revision "$REVISION" \
  --exclude "$RECIPE_DIR/excluded_stick_x_sources.tsv" --out "$WORK/sources.tsv"
