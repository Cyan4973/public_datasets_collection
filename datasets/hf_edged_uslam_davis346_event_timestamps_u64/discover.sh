#!/usr/bin/env bash
# Authoring-time discovery (not part of download/build). Documents how the
# 3 bags in bags.tsv were chosen: lists the HF repo at the pinned revision,
# range-fetches the 8 KiB head and the trailing index section (index_pos..EOF,
# 80-290 KiB) of all 13 bags, and prints per bag: connections, /dvs/events
# message count, ROS-time clock regime (Unix epoch vs boot-relative), duration
# and an estimate of the event volume (bag bytes minus image/IMU/pose payload,
# divided by 13 bytes per event). Writes only to $DISCOVER_DIR
# (default /tmp/autocollect/<id>/discover).
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATASET_ID="hf_edged_uslam_davis346_event_timestamps_u64"
OUT="${DISCOVER_DIR:-/tmp/autocollect/$DATASET_ID/discover}"
REPO="sebnem-byte/drone-navigation-event-camera"
REV="23fc89c1e188593675b5624dd2bd2e6f7de71811"
BASE_URL="https://huggingface.co/datasets/$REPO/resolve/$REV"
export PYTHONDONTWRITEBYTECODE=1
mkdir -p "$OUT"

curl -fsSL --max-time 60 -o "$OUT/api.json" "https://huggingface.co/api/datasets/$REPO/revision/$REV?blobs=true"
python3 -I -c '
import json, sys
d = json.load(open(sys.argv[1]))
for s in d["siblings"]:
    if s["rfilename"].endswith(".bag"):
        print(s["rfilename"], s["size"], s["lfs"]["sha256"])
' "$OUT/api.json" > "$OUT/bags.txt"

while read -r path size sha; do
  n="${path//\//_}"
  curl -fsSL --max-time 60 -r 0-8191 -o "$OUT/$n.head" "$BASE_URL/$path"
  ip="$(python3 -I "$RECIPE_DIR/scripts/discover.py" index-pos "$OUT/$n.head")"
  curl -fsSL --max-time 120 -r "$ip-$((size - 1))" -o "$OUT/$n.tail" "$BASE_URL/$path"
done < "$OUT/bags.txt"

python3 -I "$RECIPE_DIR/scripts/discover.py" report "$OUT"
