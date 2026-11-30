#!/usr/bin/env bash
# Documents how selection.tsv was produced (metadata-only; not part of the
# download/build path).  Fetches the Dataverse dataset JSON, the original
# process_parameters table and the 512 KiB tail of each of the 18 corner zips
# (central directories only, ~9 MB total), then runs the deterministic
# selection rule.  Usage: bash discover.sh [SCRATCH_DIR]
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SCRATCH="${1:-/tmp/autocollect/darus_ddacs_dp600_deep_drawing_blank_shell_stress_f64/discover}"
API="https://darus.uni-stuttgart.de/api"
TAIL_BYTES=524288
mkdir -p "$SCRATCH/cd"

curl -fsSL --retry 5 --max-time 120 -o "$SCRATCH/dataset.json" \
  "$API/datasets/:persistentId/?persistentId=doi:10.18419/DARUS-4801"
curl -fsSL --retry 5 --max-time 300 -o "$SCRATCH/process_parameters.tab" \
  "$API/access/datafile/566626?format=original"

python3 -I - "$SCRATCH/dataset.json" > "$SCRATCH/zips.txt" <<'PY'
import json, sys
for f in json.load(open(sys.argv[1]))["data"]["latestVersion"]["files"]:
    df = f["dataFile"]; stem = df["filename"][:-4]
    if df["filename"].endswith(".zip") and "_" in stem and stem.replace("_", "").isdigit():
        print(df["id"], df["filesize"])
PY

while read -r fid size; do
  [ -s "$SCRATCH/cd/$fid.cd.tsv" ] && continue
  start=$((size - TAIL_BYTES))
  curl -fsSL --retry 5 --max-time 300 --range "$start-$((size - 1))" \
    -o "$SCRATCH/cd/$fid.tail" "$API/access/datafile/$fid"
  python3 -I "$RECIPE_DIR/scripts/ddacs_zip.py" tail-entries \
    "$SCRATCH/cd/$fid.tail" "$start" "$size" "$SCRATCH/cd/$fid.cd.tsv"
  rm -f "$SCRATCH/cd/$fid.tail"
done < "$SCRATCH/zips.txt"

python3 -I "$RECIPE_DIR/scripts/select_sims.py" "$SCRATCH/dataset.json" \
  "$SCRATCH/process_parameters.tab" "$SCRATCH/cd" "$SCRATCH/selection.tsv"
echo "wrote $SCRATCH/selection.tsv (copy to $RECIPE_DIR/selection.tsv after review)"
