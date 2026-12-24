#!/usr/bin/env bash
# Author-time discovery (not part of the acceptance path): resolves the pinned
# list of 200x SCA CASA clips and their frame offsets into clips.tsv.
#   OUT=/tmp/autocollect/<id>/discover bash discover.sh
# Fetches: the HF tree API listing of each sys-casa/rawdata/sub-* folder at the
# pinned revision, all 140 JSON sidecars (~1 KB each), and for each 200x clip
# the first 8,192 bytes (AVI header) and the idx1 tail (~14.8 KB). ~3 MB total.
set -euo pipefail
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
OUT="${OUT:?set OUT to a scratch directory}"
REPO="DFL-KamLab/HSMV_A-Dataset-of-Human-Sperm-Microscopy-Videos"
REV="25ad3109b14619cd526cffa5f139747b9ebc9e22"
API="https://huggingface.co/api/datasets/$REPO/tree/$REV/sys-casa/rawdata"
RES="https://huggingface.co/datasets/$REPO/resolve/$REV"
C=(curl -fsSL --retry 5 --retry-delay 3 --retry-all-errors --max-time 300)
mkdir -p "$OUT/tree" "$OUT/side" "$OUT/hdr" "$OUT/idx1"
export PYTHONDONTWRITEBYTECODE=1

"${C[@]}" "$API" -o "$OUT/tree/rawdata.json"
for s in $(python3 -I -B -c "import json,sys;[print(x['path'].rsplit('/',1)[1]) for x in json.load(open(sys.argv[1])) if x['type']=='directory']" "$OUT/tree/rawdata.json"); do
  [ -s "$OUT/tree/$s.json" ] || "${C[@]}" "$API/$s?recursive=true" -o "$OUT/tree/$s.json"
done
python3 -I -B -c "
import json,glob,sys
for f in sorted(glob.glob(sys.argv[1]+'/tree/sub-*.json')):
    for x in json.load(open(f)):
        if x['path'].endswith('_video.json'): print(x['path'])" "$OUT" > "$OUT/sidecars.txt"
while read -r p; do
  [ -s "$OUT/side/${p##*/}" ] || "${C[@]}" "$RES/$p" -o "$OUT/side/${p##*/}"
done < "$OUT/sidecars.txt"
python3 -I -B "$RECIPE_DIR/scripts/discover.py" select "$OUT"
while IFS=$'\t' read -r cid path _rest; do
  [ -s "$OUT/hdr/$cid.bin" ] || "${C[@]}" -r 0-8191 "$RES/$path" -o "$OUT/hdr/$cid.bin"
done < "$OUT/selected.tsv"
python3 -I -B "$RECIPE_DIR/scripts/discover.py" idx1 "$OUT"
while IFS=$'\t' read -r cid path start end; do
  [ -s "$OUT/idx1/$cid.bin" ] || "${C[@]}" -r "$start-$end" "$RES/$path" -o "$OUT/idx1/$cid.bin"
done < "$OUT/idx1_requests.tsv"
python3 -I -B "$RECIPE_DIR/scripts/discover.py" pin "$OUT" "$RECIPE_DIR"
