#!/usr/bin/env bash
# Authoring-time discovery (not part of the download/build/verify path).
# Documents how segments.tsv was produced:
#   1. fetch database.json at the pinned HF revision and check its SHA-256;
#   2. derive the deterministic TOYOTA_RAV4_TSS2 selection (scripts/ccs_wheel.py
#      select: one segment per route, the smallest
#      sha256("openzl-ccs-rav4-tss2-fl-v1:" + entry); then at most 10 routes per
#      device, again by smallest key);
#   3. POST the selected rlog paths to the HF paths-info API (100 per page) and
#      pin each file's size and LFS SHA-256 in segments.tsv.
# Scratch goes to DISCOVER_DIR (default /tmp/autocollect/<id>/discover).
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATASET_ID="hf_commaai_ccs_toyota_rav4_tss2_wheel_speed_fl_u16"
REVISION="edb6480d0e0b5775fde7150c01bcdd5b78d0ad32"
REPO="https://huggingface.co/datasets/commaai/commaCarSegments"
API="https://huggingface.co/api/datasets/commaai/commaCarSegments/paths-info/$REVISION"
WORK="${DISCOVER_DIR:-/tmp/autocollect/$DATASET_ID/discover}"
PY="$RECIPE_DIR/scripts/ccs_wheel.py"
mkdir -p "$WORK/pages"

curl -fsSL --retry 5 --max-time 300 -o "$WORK/database.json" "$REPO/resolve/$REVISION/database.json"
python3 -I "$PY" select --database "$WORK/database.json" --out "$WORK/selection.txt"

rm -f "$WORK"/pages/*.json "$WORK"/chunk_*
split -l 100 -d -a 3 "$WORK/selection.txt" "$WORK/chunk_"
for chunk in "$WORK"/chunk_*; do
  name="$(basename "$chunk")"
  python3 -I -c 'import json,sys; print(json.dumps({"paths": ["segments/%s/rlog.zst" % l.strip() for l in open(sys.argv[1]) if l.strip()], "expand": False}))' \
    "$chunk" > "$WORK/$name.req.json"
  curl -fsS --retry 5 --max-time 120 -X POST -H 'Content-Type: application/json' \
    --data-binary "@$WORK/$name.req.json" -o "$WORK/pages/$name.json" "$API"
done
python3 -I "$PY" merge-paths-info --selection "$WORK/selection.txt" --pages-dir "$WORK/pages" \
  --out "$RECIPE_DIR/segments.tsv"
sha256sum "$RECIPE_DIR/segments.tsv"
