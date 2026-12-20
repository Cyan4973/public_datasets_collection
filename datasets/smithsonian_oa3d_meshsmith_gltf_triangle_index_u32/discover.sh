#!/usr/bin/env bash
# Documents how selection.tsv was resolved (run once at authoring time,
# 2026-12-20). Not part of the acquisition path: download.sh only fetches the
# packages pinned in selection.tsv.
#
#   DISCOVER_DIR=/tmp/oa3d_discover bash discover.sh [out_selection.tsv]
#
# 1. Anonymous S3 ListObjectsV2 of s3://smithsonian-open-access/3d/<c> for the
#    16 hex first characters c (no delimiter; ~104k keys, ~28 MB of XML).
# 2. GET every top-level '*-high.gltf' (~2.4 KB) and scene.svx.json (~4 KB).
# 3. scripts/discover.py applies the JSON-level eligibility rules and the
#    record-hash subset, and writes the selection.
# No Smithsonian API (api.si.edu) or key is used. Files are cached; re-runs
# only fetch what is missing.
set -euo pipefail
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
W="${DISCOVER_DIR:-/tmp/autocollect/smithsonian_oa3d_meshsmith_gltf_triangle_index_u32}"
OUT="${1:-$W/selection.tsv}"
B="https://smithsonian-open-access.s3-us-west-2.amazonaws.com"
mkdir -p "$W/lst" "$W/meta"

list_prefix() {
  local c="$1" n=0 tok="" f
  while :; do
    f="$W/lst/list_${c}_$(printf %03d "$n").xml"
    if [[ ! -s "$f" ]]; then
      local args=(-fsS --retry 5 --max-time 120 -G "$B/" --data-urlencode list-type=2 --data-urlencode "prefix=3d/$c")
      [[ -n "$tok" ]] && args+=(--data-urlencode "continuation-token=$tok")
      curl "${args[@]}" -o "$f.part"
      mv "$f.part" "$f"
    fi
    tok=$(grep -o '<NextContinuationToken>[^<]*' "$f" | sed 's/<NextContinuationToken>//' || true)
    [[ -z "$tok" ]] && break
    n=$((n + 1))
  done
}
export -f list_prefix; export W B
printf '%s\n' 0 1 2 3 4 5 6 7 8 9 a b c d e f | xargs -P 16 -I{} bash -c 'list_prefix {}'

python3 -I -B - "$W" > "$W/todo.txt" <<'PY'
import glob, re, sys
w = sys.argv[1]
for f in sorted(glob.glob(f"{w}/lst/list_*.xml")):
    for k in re.findall(r"<Key>([^<]*)</Key>", open(f).read()):
        p = k.split("/")
        if len(p) == 3 and (p[2].endswith("-high.gltf") or p[2] == "scene.svx.json"):
            print(k)
PY
xargs -P 16 -I{} sh -c 'o="$0/meta/{}"; [ -s "$o" ] || { mkdir -p "$(dirname "$o")"; curl -fsS --retry 5 --max-time 60 -o "$o" "$1/{}"; }' "$W" "$B" < "$W/todo.txt"
python3 -I -B "$RECIPE_DIR/scripts/discover.py" "$W" "$OUT"
