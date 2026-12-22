#!/usr/bin/env bash
# Regenerate missions.tsv (tar path, size, LFS sha256 of the 16 selected
# missions' hesai_points.tar) at the pinned HF revision. Metadata only; not part
# of download/build. Compare the output with the committed missions.tsv.
#
# Selection rule: the 48 missions that carry data/hesai_points.tar, sorted by
# name; keep indices round(i * 47 / 15) for i = 0..15 (16 evenly spaced
# missions, 2024-10-01 to 2024-12-09).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="hf_grandtour_hesai_xt32_lidar_point_intensity_u8"
HF_REPO="leggedrobotics/grand_tour_dataset"
REVISION="af6b6dd6f91696f8ec8c98134e195514834911b2"
OUT_DIR="$DATA_ROOT/discovery/$DATASET_ID"
mkdir -p "$OUT_DIR"

curl -fsSL --max-time 120 "https://huggingface.co/api/datasets/$HF_REPO/revision/$REVISION" -o "$OUT_DIR/api.json"
python3 -I - "$OUT_DIR/api.json" "$OUT_DIR/req.json" <<'PY'
import json, sys
d = json.load(open(sys.argv[1]))
names = [s["rfilename"] for s in d["siblings"]]
missions = sorted({n.split("/")[0] for n in names if n[:2] == "20" and "/" in n})
paths = sorted(n for n in names if n.endswith("/data/hesai_points.tar"))
print(f"sha={d.get('sha')} missions={len(missions)} hesai_points_tars={len(paths)}")
print("missions without the tar:", [m for m in missions if f"{m}/data/hesai_points.tar" not in paths])
json.dump({"paths": paths, "expand": False}, open(sys.argv[2], "w"))
PY
curl -fsSL --max-time 120 -X POST -H "Content-Type: application/json" --data @"$OUT_DIR/req.json" \
  "https://huggingface.co/api/datasets/$HF_REPO/paths-info/$REVISION" -o "$OUT_DIR/paths_info.json"
python3 -I - "$OUT_DIR/paths_info.json" "$OUT_DIR/missions.tsv" <<'PY'
import json, sys
d = sorted(json.load(open(sys.argv[1])), key=lambda x: x["path"])
K = 16
sel = sorted({round(i * (len(d) - 1) / (K - 1)) for i in range(K)})
with open(sys.argv[2], "w") as f:
    f.write("mission\ttar_path\ttar_size\ttar_lfs_sha256\n")
    for i in sel:
        x = d[i]
        f.write(f"{x['path'].split('/')[0]}\t{x['path']}\t{x['size']}\t{x['lfs']['oid']}\n")
print(f"tars={len(d)} selected={len(sel)} indices={sel}")
PY
echo "wrote $OUT_DIR/missions.tsv"
