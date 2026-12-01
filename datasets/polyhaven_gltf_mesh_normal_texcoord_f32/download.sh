#!/usr/bin/env bash
# Fetch the pinned Poly Haven glTF 1k JSON + shared .bin buffer for every row
# of selection.tsv (no textures), plus the license page. Every file is
# validated against the size and MD5 published by api.polyhaven.com/files.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) BASE="$DATA_DIR" ;; *) BASE="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="polyhaven_gltf_mesh_normal_texcoord_f32"
DL="$BASE/downloads/$DATASET_ID"
LOG_DIR="$BASE/logs/$DATASET_ID"
UA="openzl-public-datasets-gltf/1.0"
mkdir -p "$DL/gltf" "$DL/bin" "$DL/metadata" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

valid() {  # path size md5
  [[ -f "$1" ]] && [[ "$(stat -c %s "$1")" == "$2" ]] && [[ "$(md5sum "$1" | cut -d' ' -f1)" == "$3" ]]
}

fetch() {  # url target size md5
  local url="$1" target="$2" size="$3" md5="$4" attempt
  if valid "$target" "$size" "$md5"; then return 0; fi
  for attempt in 1 2 3; do
    curl -fL -sS -C - --retry 10 --retry-delay 5 --speed-limit 1024 --speed-time 120 \
      --user-agent "$UA" -o "$target.part" "$url" || true
    if valid "$target.part" "$size" "$md5"; then
      mv "$target.part" "$target"
      return 0
    fi
    echo "retry $attempt: invalid payload for $target (size $(stat -c %s "$target.part" 2>/dev/null || echo 0), want $size)"
    rm -f "$target.part"
  done
  echo "unable to acquire valid $url" >&2
  return 1
}

curl -fsSL --retry 5 --retry-delay 3 --max-time 120 --user-agent "$UA" \
  -o "$DL/metadata/polyhaven_license.html.part" https://polyhaven.com/license
mv "$DL/metadata/polyhaven_license.html.part" "$DL/metadata/polyhaven_license.html"
lic="$(tr 'A-Z' 'a-z' < "$DL/metadata/polyhaven_license.html")"
for phrase in "our assets are all licensed as" "creativecommons.org/publicdomain/zero/1.0" "3d models"; do
  grep -qF "$phrase" <<< "$lic" || { echo "license page lacks expected phrase: $phrase" >&2; exit 1; }
done
echo "license page OK"

n=0
total=0
while IFS=$'\t' read -r asset_id polycount nverts nuv gltf_url gltf_size gltf_md5 bin_name bin_url bin_size bin_md5 generator; do
  [[ "$asset_id" == "asset_id" ]] && continue
  fetch "$gltf_url" "$DL/gltf/$asset_id.gltf" "$gltf_size" "$gltf_md5"
  fetch "$bin_url" "$DL/bin/$asset_id.bin" "$bin_size" "$bin_md5"
  n=$((n + 1))
  total=$((total + gltf_size + bin_size))
  (( n % 25 == 0 )) && echo "progress: $n assets, $total bytes"
done < "$RECIPE_DIR/selection.tsv"
echo "fetched and validated $n assets, $total bytes"

# Semantic check: each glTF parses, is version 2.0, and its single buffer
# names the pinned .bin with the exact byteLength.
python3 -I - "$RECIPE_DIR/selection.tsv" "$DL" <<'PY'
import json, os, sys
sel, dl = sys.argv[1], sys.argv[2]
with open(sel) as fh:
    cols = fh.readline().rstrip("\n").split("\t")
    rows = [dict(zip(cols, l.rstrip("\n").split("\t"))) for l in fh if l.strip()]
for r in rows:
    doc = json.load(open(os.path.join(dl, "gltf", r["asset_id"] + ".gltf"), encoding="utf-8"))
    bufs = doc.get("buffers", [])
    if doc.get("asset", {}).get("version") != "2.0" or len(bufs) != 1:
        raise SystemExit(f"{r['asset_id']}: not a single-buffer glTF 2.0")
    if bufs[0].get("uri") != r["bin_name"] or int(bufs[0]["byteLength"]) != int(r["bin_size"]):
        raise SystemExit(f"{r['asset_id']}: buffer does not match pinned .bin")
    for e in doc.get("extensionsUsed", []) + doc.get("extensionsRequired", []):
        if not (e.startswith("KHR_materials_") or e == "KHR_texture_transform"):
            raise SystemExit(f"{r['asset_id']}: geometry-affecting glTF extension {e}")
print(f"semantic check OK for {len(rows)} glTF/.bin pairs")
PY
echo "[$(date -Is)] download done dataset=$DATASET_ID"
