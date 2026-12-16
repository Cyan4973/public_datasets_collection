#!/usr/bin/env bash
# Documents how pins.tsv was resolved (metadata only: one tree listing and 47
# 64 KiB footer suffixes, about 3 MB). Not part of the download/build path.
#   bash discover.sh            -> rewrites pins.tsv next to this script
set -euo pipefail

DATASET_ID="hf_wmu_ouster_os1_64_range_mm_u32"
REV="ffb426ec2b7bb88fcdaa3c9b5e16980ebaf246ad"
REPO="AD-Assurance-Lab/ouster-lidar-drives"
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
WORK="$DATA_DIR/discover/$DATASET_ID"
mkdir -p "$WORK/tails"

curl -fsS --retry 5 --max-time 120 \
  "https://huggingface.co/api/datasets/$REPO/tree/$REV/niro_2021?recursive=true" -o "$WORK/tree.json"

python3 -I - "$WORK/tree.json" <<'PY' > "$WORK/paths.txt"
import json, sys
for e in sorted(json.load(open(sys.argv[1])), key=lambda e: e["path"]):
    if e["type"] == "file" and "/lidar/scans_" in e["path"] and e["path"].endswith(".parquet"):
        print(e["path"])
PY

while read -r p; do
  out="$WORK/tails/${p//\//__}.tail"
  [[ -s "$out" ]] && continue
  curl -fsSL --retry 5 --max-time 120 -r -65536 \
    "https://huggingface.co/datasets/$REPO/resolve/$REV/$p" -o "$out.part"
  mv "$out.part" "$out"
done < "$WORK/paths.txt"

python3 -I "$HERE/scripts/discover_pins.py" "$WORK/tree.json" "$WORK/tails" "$HERE/pins.tsv"
