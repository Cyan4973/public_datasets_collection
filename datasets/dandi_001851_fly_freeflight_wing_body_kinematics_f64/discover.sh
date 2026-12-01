#!/usr/bin/env bash
# Documents how assets.tsv was resolved (run once at authoring time; download.sh
# does not need it). Fetches only small JSON metadata: the published version
# record, both listing pages (1663 assets) and the per-asset metadata of the
# 866 .nwb assets (for their sha2-256 and dandi-etag, which the listing lacks),
# then writes assets.tsv in path order. The 797 .mp4 assets are never touched.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="dandi_001851_fly_freeflight_wing_body_kinematics_f64"
META_DIR="$DATA_ROOT/downloads/$DATASET_ID/metadata"
API="https://api.dandiarchive.org/api/dandisets/001851/versions/0.260521.0237"
export PYTHONDONTWRITEBYTECODE=1

mkdir -p "$META_DIR/assets"
get() { curl -fsSL --retry 5 --retry-delay 3 --max-time 120 -o "$2.part" "$1" && mv "$2.part" "$2"; }

get "$API/" "$META_DIR/dandiset_version.json"
get "$API/assets/?order=path&page=1&page_size=1000" "$META_DIR/assets_page1.json"
get "$API/assets/?order=path&page=2&page_size=1000" "$META_DIR/assets_page2.json"
python3 - "$META_DIR" > "$META_DIR/nwb_asset_ids.txt" <<'EOF'
import json, sys
from pathlib import Path
d = Path(sys.argv[1])
for n in (1, 2):
    for r in json.loads((d / f"assets_page{n}.json").read_text())["results"]:
        if r["path"].endswith(".nwb"):
            print(r["asset_id"])
EOF
while read -r asset_id; do
  [ -s "$META_DIR/assets/$asset_id.json" ] || get "$API/assets/$asset_id/" "$META_DIR/assets/$asset_id.json"
done < "$META_DIR/nwb_asset_ids.txt"
python3 "$RECIPE_DIR/scripts/fly.py" discover --download-dir "$DATA_ROOT/downloads/$DATASET_ID" --recipe-dir "$RECIPE_DIR"
