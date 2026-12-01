#!/usr/bin/env bash
# Documents how selection.tsv was resolved. Not part of the acquisition path:
# download.sh only fetches the pinned rows of selection.tsv.
#
# Fetches the Poly Haven model list, every model's /files metadata and its
# small 1k .gltf JSON (accessor table only; no .bin, no textures), then runs
# scripts/discover.py to write selection.tsv and skipped.tsv.
#
# Usage: DISCOVER_DIR=/tmp/somewhere bash discover.sh
set -euo pipefail
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DISCOVER_DIR="${DISCOVER_DIR:-/tmp/autocollect/polyhaven_gltf_mesh_normal_texcoord_f32/discover}"
UA="openzl-public-datasets-gltf/1.0"
mkdir -p "$DISCOVER_DIR/files" "$DISCOVER_DIR/gltf"

fetch() {  # url out
  local url="$1" out="$2"
  [[ -s "$out" ]] && return 0
  curl -fsSL --retry 5 --retry-delay 3 --max-time 120 --user-agent "$UA" -o "$out.part" "$url"
  mv "$out.part" "$out"
}

fetch "https://api.polyhaven.com/assets?t=models" "$DISCOVER_DIR/assets.json"
python3 -I -c '
import json,sys
d=json.load(open(sys.argv[1]))
print("\n".join(sorted(d)))' "$DISCOVER_DIR/assets.json" > "$DISCOVER_DIR/ids.txt"
echo "models: $(wc -l < "$DISCOVER_DIR/ids.txt")"

while read -r id; do
  fetch "https://api.polyhaven.com/files/$id" "$DISCOVER_DIR/files/$id.json"
  url="$(python3 -I -c '
import json,sys
g=json.load(open(sys.argv[1])).get("gltf",{})
r=g.get("1k") or (g[sorted(g, key=lambda k:int(k.rstrip("k")))[0]] if g else None)
print(r["gltf"]["url"] if r else "")' "$DISCOVER_DIR/files/$id.json")"
  [[ -z "$url" ]] && { echo "no gltf: $id"; continue; }
  fetch "$url" "$DISCOVER_DIR/gltf/$id.gltf"
done < "$DISCOVER_DIR/ids.txt"

python3 -I "$RECIPE_DIR/scripts/discover.py" "$DISCOVER_DIR" "$RECIPE_DIR"
