#!/usr/bin/env bash
# Documentation of how files.tsv was resolved (not part of the download/build path).
#
# 1. Fetch the Dataverse dataset JSON (version 1.0, CC0 1.0).
# 2. Fetch the first 8 KiB of every .hdcv datafile with a range GET (574 x 8 KiB).
# 3. Run scripts/select_files.py to parse each INI config block, keep the
#    gain-1000 standard-waveform files, and pick an evenly spaced subset per
#    experiment-day directory under a 25,000,000-byte per-directory budget.
#
# Usage: bash discover.sh [WORK_DIR]   (default /tmp/autocollect/<id>/discover)
set -euo pipefail
export PYTHONDONTWRITEBYTECODE=1

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATASET_ID="uva_dataverse_donarski_hdcv_fscv_carbon_fiber_current_i16"
WORK_DIR="${1:-/tmp/autocollect/$DATASET_ID/discover}"
API="https://dataverse.lib.virginia.edu/api"
PID="doi:10.18130/V3/CSSH1Y"
mkdir -p "$WORK_DIR/hdr"

curl -fsSL --max-time 120 -o "$WORK_DIR/dataset.json" \
  "$API/datasets/:persistentId/?persistentId=$PID"

python3 -I - "$WORK_DIR/dataset.json" > "$WORK_DIR/hdcv_ids.txt" <<'PY'
import json, sys
files = json.load(open(sys.argv[1]))["data"]["latestVersion"]["files"]
for f in files:
    if f["label"].endswith(".hdcv"):
        print(f["dataFile"]["id"])
PY

while read -r fid; do
  [ -s "$WORK_DIR/hdr/$fid.bin" ] && continue
  curl -fsSL --max-time 60 -r 0-8191 -o "$WORK_DIR/hdr/$fid.bin" "$API/access/datafile/$fid"
done < "$WORK_DIR/hdcv_ids.txt"

python3 -I "$RECIPE_DIR/scripts/select_files.py" \
  --dataset-json "$WORK_DIR/dataset.json" \
  --header-dir "$WORK_DIR/hdr" \
  --output "$WORK_DIR/files.tsv"
echo "wrote $WORK_DIR/files.tsv (compare with $RECIPE_DIR/files.tsv)"
