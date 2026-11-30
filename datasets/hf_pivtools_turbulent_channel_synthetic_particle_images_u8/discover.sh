#!/usr/bin/env bash
# Documents how pins.tsv was resolved (not part of the download path).
# Queries the Hugging Face paths-info API at the pinned revision for the
# planar_clean frames B00001_A..B00050_B and compares the LFS size + sha256
# with pins.tsv. LICENSE and README.md are plain git blobs (no LFS sha256), so
# their pins were computed with sha256sum over the files fetched from
# $BASE/LICENSE and $BASE/README.md on 2026-11-30.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATASET_ID="hf_pivtools_turbulent_channel_synthetic_particle_images_u8"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) ;; *) DATA_DIR="$REPO_ROOT/$DATA_DIR" ;; esac
OUT="$DATA_DIR/discovery/$DATASET_ID"
REVISION="02ce80485cf859692126cc5f90fdc5b727608951"
API="https://huggingface.co/api/datasets/MTT69/TurbulentChannel"
mkdir -p "$OUT"

python3 -I - "$OUT/request.json" <<'EOF'
import json, sys
paths = [f"planar_clean/B{i:05d}_{f}.tif" for i in range(1, 51) for f in "AB"]
json.dump({"paths": paths, "expand": True}, open(sys.argv[1], "w"))
EOF
curl --fail --silent --show-error --max-time 120 -X POST \
  -H "Content-Type: application/json" --data @"$OUT/request.json" \
  --output "$OUT/paths_info.json" "$API/paths-info/$REVISION"
curl --fail --silent --show-error --max-time 120 \
  --output "$OUT/revision.json" "$API/revision/$REVISION"

python3 -I - "$OUT/paths_info.json" "$RECIPE_DIR/pins.tsv" <<'EOF'
import json, sys
info = {x["path"]: x for x in json.load(open(sys.argv[1]))}
pins = [l.split("\t") for l in open(sys.argv[2]).read().splitlines() if l and not l.startswith("#")]
bad = 0
for path, size, sha in pins:
    if not path.startswith("planar_clean/"):
        continue
    x = info.get(path)
    if not x or x["size"] != int(size) or x["lfs"]["oid"] != sha:
        print("MISMATCH", path); bad += 1
print(f"checked {sum(1 for p in pins if p[0].startswith('planar_clean/'))} frame pins, mismatches={bad}")
sys.exit(1 if bad else 0)
EOF
