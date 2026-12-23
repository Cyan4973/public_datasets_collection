#!/usr/bin/env bash
# Documentation of how resources.tsv was resolved (not part of the acceptance path;
# download.sh uses the committed resources.tsv). Fetches the HF tree listing at the
# pinned revision and a 64 KiB tail of each of the 18 parquet files (~1.2 MB total),
# then prints resources.tsv to stdout.
set -euo pipefail
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="hf_guitarset_hexpickup_string_f0_contour_hz_f64"
REV="4aca25487bef5cb0d2c4ec146218f9145402a776"
WORK="${DISCOVER_DIR:-$DATA_ROOT/discover/$DATASET_ID}"
mkdir -p "$WORK/tails"
curl -fsSL --retry 5 --max-time 120 -o "$WORK/tree.json" \
  "https://huggingface.co/api/datasets/jhartquist/guitarset/tree/$REV/data/train"
python3 -I - "$WORK/tree.json" <<'PY' > "$WORK/files.txt"
import json, sys
for x in json.load(open(sys.argv[1])):
    if x["path"].endswith(".parquet"):
        print(x["path"])
PY
while read -r path; do
  stem="$(basename "$path" .parquet)"
  curl -fsSL --retry 5 --max-time 120 -r -65536 -o "$WORK/tails/$stem.tail" \
    "https://huggingface.co/datasets/jhartquist/guitarset/resolve/$REV/$path"
done < "$WORK/files.txt"
python3 -I -B "$RECIPE_DIR/scripts/discover.py" "$WORK/tree.json" "$WORK/tails"
