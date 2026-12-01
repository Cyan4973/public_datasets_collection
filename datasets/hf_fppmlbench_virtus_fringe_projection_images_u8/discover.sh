#!/usr/bin/env bash
# Metadata-only discovery: list fpp_synthetic_dataset/ at the pinned revision
# through the Hugging Face tree API, confirm 50 objects x 6 viewpoints x 52
# fringe frames, and (re)write pins.tsv with path, size and LFS sha256 of the
# pinned frame set plus the dataset card. Not run by download.sh; kept to
# document how pins.tsv was produced. Output goes to $OUT (default: pins.tsv
# next to this script).
set -euo pipefail
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REV="4b4a095c2e8018a19dced96d5f8991c1b10ce874"
API="https://huggingface.co/api/datasets/aharoon/fpp-ml-bench/tree/$REV"
OUT="${OUT:-$RECIPE_DIR/pins.tsv}"
WORK="$(mktemp -d /tmp/fppmlbench_discover.XXXXXX)"
trap 'rm -rf "$WORK"' EXIT

curl -fsSL --retry 5 --max-time 120 -o "$WORK/top.json" "$API/fpp_synthetic_dataset"
python3 -I -c '
import json, sys
d = json.load(open(sys.argv[1]))
for e in d:
    if e["type"] == "directory" and not e["path"].endswith("/depth_information"):
        print(e["path"].split("/")[-1])
' "$WORK/top.json" > "$WORK/objects.txt"
echo "objects=$(wc -l < "$WORK/objects.txt")"
while read -r obj; do
  curl -fsSL --retry 5 --max-time 120 -D "$WORK/$obj.hdr" -o "$WORK/$obj.json" \
    "$API/fpp_synthetic_dataset/$obj?recursive=true"
  if grep -qi '^link:' "$WORK/$obj.hdr"; then
    echo "FATAL: paginated listing for $obj" >&2; exit 1
  fi
done < "$WORK/objects.txt"
curl -fsSL --retry 5 --max-time 60 -o "$WORK/README.md" \
  "https://huggingface.co/datasets/aharoon/fpp-ml-bench/resolve/$REV/README.md"
python3 -I "$RECIPE_DIR/scripts/fpp_discover.py" "$WORK" "$OUT"
