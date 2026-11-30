#!/usr/bin/env bash
# Documents how sources.tsv / excluded.tsv were resolved (run once on
# 2026-11-30; not part of the download/build path). Fetches the version-1.0
# file list, range-probes the 6144-byte ABF header of each of the 413
# non-auto-named .abf files, then a 4096-byte data window of each
# header-passing candidate (to catch re-saved copies), and regenerates the
# two TSVs in place. About 2.6 MB of range requests in total.
#
# Pass 3 (partial overlaps, added in repair 1): cropped re-saves of another
# recording cannot be seen in a fixed 4096-byte window, so the full data
# sections of the header-passing candidates are compared with the 64-byte
# anchor-key rule documented in scripts/discover.py (raw and int16-delta
# domains); the shorter file of each overlapping pair moves to excluded.tsv.
# This pass reads the candidates from $DATA_DIR/downloads/<id>/abf/ (they were
# all present there when the list was resolved) and fails if one is missing.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="dataverse_yiqibu_voltage_clamp_current_i16"
WORK="$DATA_ROOT/discovery/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
VERSION_URL="https://dataverse.harvard.edu/api/datasets/:persistentId/versions/1.0?persistentId=doi:10.7910/DVN/YIQIBU"
ACCESS_BASE="https://dataverse.harvard.edu/api/access/datafile"
UA="openzl-public-datasets-yiqibu-abf/1.0"

mkdir -p "$WORK/hdr" "$WORK/win" "$LOG_DIR"
exec > >(tee "$LOG_DIR/discover.latest.log") 2>&1

curl -fsSL --max-time 300 --user-agent "$UA" -o "$WORK/ds.json" "$VERSION_URL"
python3 -I -c '
import json, re, sys
for f in json.load(open(sys.argv[1]))["data"]["files"]:
    n = f["dataFile"]["filename"]
    if n.lower().endswith(".abf") and not re.match(r"^\d{4}_\d{2}_\d{2}_\d{4}\.abf$", n):
        print(f["dataFile"]["id"])
' "$WORK/ds.json" > "$WORK/named_ids.txt"
while read -r id; do
  [ -s "$WORK/hdr/$id.bin" ] || curl -fsSL --max-time 60 --retry 3 --user-agent "$UA" \
    -r 0-6143 -o "$WORK/hdr/$id.bin" "$ACCESS_BASE/$id"
done < "$WORK/named_ids.txt"
python3 -I "$RECIPE_DIR/scripts/discover.py" --dataset-json "$WORK/ds.json" \
  --headers "$WORK/hdr" --out-dir "$WORK" --list-window-ids > "$WORK/window_ids.txt"
start=$((6144 + 2 * 200000))
while read -r id; do
  [ -s "$WORK/win/$id.bin" ] || curl -fsSL --max-time 60 --retry 3 --user-agent "$UA" \
    -r "$start-$((start + 4095))" -o "$WORK/win/$id.bin" "$ACCESS_BASE/$id"
done < "$WORK/window_ids.txt"
python3 -I "$RECIPE_DIR/scripts/discover.py" --dataset-json "$WORK/ds.json" \
  --headers "$WORK/hdr" --windows "$WORK/win" --out-dir "$RECIPE_DIR"
python3 -I "$RECIPE_DIR/scripts/discover.py" --dataset-json "$WORK/ds.json" \
  --headers "$WORK/hdr" --out-dir "$RECIPE_DIR" --refine-existing \
  --abf-dir "$DATA_ROOT/downloads/$DATASET_ID/abf"
