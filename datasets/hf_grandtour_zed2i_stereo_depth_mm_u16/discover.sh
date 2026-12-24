#!/usr/bin/env bash
# Documents how sources.tsv was resolved (run 2026-12-24); not needed for a
# normal download. Lists the mission directories at the pinned HF revision,
# asks the paths-info API for every <mission>/images/zed2i_depth_image.tar,
# and writes mission / path / size / Git-LFS sha256 for each tar that exists
# with a non-zero size. Writes to $DATA_DIR/downloads/<id>/sources.discovered.tsv
# and diffs it against the committed sources.tsv.
set -euo pipefail
REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="hf_grandtour_zed2i_stereo_depth_mm_u16"
HF_REPO="leggedrobotics/grand_tour_dataset"
REVISION="af6b6dd6f91696f8ec8c98134e195514834911b2"
OUT="$DATA_ROOT/downloads/$DATASET_ID/discover"
mkdir -p "$OUT"
UA="openzl-public-datasets-grandtour-zed2i-depth/1.0"

curl --fail --silent --show-error --location --retry 5 --retry-all-errors --max-time 120 \
  --user-agent "$UA" --output "$OUT/top.json" \
  "https://huggingface.co/api/datasets/$HF_REPO/tree/$REVISION"
python3 -I - "$OUT/top.json" "$OUT/req.json" <<'PY'
import json, sys
dirs = sorted(x["path"] for x in json.load(open(sys.argv[1])) if x["type"] == "directory")
json.dump({"paths": [d + "/images/zed2i_depth_image.tar" for d in dirs], "expand": False}, open(sys.argv[2], "w"))
print(f"mission_dirs={len(dirs)}")
PY
curl --fail --silent --show-error --location --retry 5 --retry-all-errors --max-time 120 \
  --user-agent "$UA" -X POST -H "Content-Type: application/json" --data @"$OUT/req.json" \
  --output "$OUT/paths_info.json" \
  "https://huggingface.co/api/datasets/$HF_REPO/paths-info/$REVISION"
python3 -I - "$OUT/req.json" "$OUT/paths_info.json" "$OUT/sources.discovered.tsv" <<'PY'
import json, sys
want = json.load(open(sys.argv[1]))["paths"]
got = {x["path"]: x for x in json.load(open(sys.argv[2]))}
with open(sys.argv[3], "w") as f:
    f.write("mission\ttar_path\ttar_size\ttar_lfs_sha256\n")
    for p in want:
        x = got.get(p)
        if x is None or int(x.get("size", 0)) <= 0:
            print(f"skip (missing or empty): {p}")
            continue
        f.write(f"{p.split('/')[0]}\t{p}\t{x['size']}\t{x['lfs']['oid']}\n")
PY
diff "$RECIPE_DIR/sources.tsv" "$OUT/sources.discovered.tsv" && echo "sources.tsv matches discovery"
