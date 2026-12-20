#!/usr/bin/env bash
# Authoring-time discovery (run 2026-12-20; NOT part of download/build).
# Reproduces screen.tsv and sources.tsv from small anonymous requests only:
#   1. ListObjectsV2 over derivative/ga_ls_wo_fq_myear_3/1-6-0/ (20 pages);
#   2. a 4 KiB header range of each of the 1,427 1986--P35Y *_frequency.tif
#      keys (IFD chain + IFD0 tile byte counts);
#   3. the single 100x100 overview tile (IFD5) of each key that passes the
#      header screen;
#   4. the producer's .sha1 sidecar of each selected tile.
# Selection logic and thresholds live in scripts/select_plan.py.
#   usage: bash scripts/discover.sh OUT_DIR
set -euo pipefail
OUT="${1:?usage: discover.sh OUT_DIR}"
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
RECIPE="$(dirname "$HERE")"
B="https://dea-public-data.s3.ap-southeast-2.amazonaws.com/"
mkdir -p "$OUT/hdrs" "$OUT/ov" "$OUT/sha1"
cd "$OUT"

tok=""; i=0
while :; do
  i=$((i + 1))
  url="${B}?list-type=2&prefix=derivative/ga_ls_wo_fq_myear_3/1-6-0/&max-keys=1000"
  if [ -n "$tok" ]; then
    url="$url&continuation-token=$(python3 -I -c 'import sys,urllib.parse;print(urllib.parse.quote(sys.argv[1],safe=""))' "$tok")"
  fi
  curl -fsS --max-time 120 --retry 5 "$url" -o "list_$i.xml"
  tok=$(python3 -I -c 'import re,sys;m=re.search(r"<NextContinuationToken>(.*?)</NextContinuationToken>",open(sys.argv[1]).read());print(m.group(1) if m else "")' "list_$i.xml")
  [ -n "$tok" ] || break
done

grep -ho '<Key>[^<]*1986--P35Y_final_frequency.tif</Key>' list_*.xml | sed 's/<[^>]*>//g' | sort > p35.txt
echo "p35_keys=$(wc -l < p35.txt)"
xargs -P 16 -I{} sh -c 'f=hdrs/$(basename "{}" .tif).hdr; [ -s "$f" ] || curl -fsS --max-time 60 --retry 3 -r 0-4095 -o "$f" "'"$B"'{}"' < p35.txt

# overview tile (IFD5) for keys passing the header screen
python3 -I -B - "$HERE" <<'PY' > ovjobs.txt
import os, sys
sys.path.insert(0, sys.argv[1])
import select_plan, wofs_cog
for key in open("p35.txt").read().split():
    d = open(f"hdrs/{os.path.basename(key)[:-4]}.hdr", "rb").read()
    if min(wofs_cog.layout(d, 0, check_ranges=False)["counts"]) >= select_plan.MIN_TILE_BYTES:
        lay = wofs_cog.layout(d, select_plan.OV_IFD, check_ranges=False)
        print(key, lay["offsets"][0], lay["counts"][0])
PY
xargs -P 16 -L1 sh -c 'f=ov/$(basename "$0" .tif).ov5; [ -s "$f" ] || curl -fsS --max-time 60 --retry 3 -r "$1-$(($1+$2-1))" -o "$f" "'"$B"'$0"' < ovjobs.txt

python3 -I -B "$HERE/select_plan.py" select "$OUT" "$RECIPE"
while read -r k; do
  n="$(basename "$k" _frequency.tif)"
  [ -s "sha1/$n.sha1" ] || curl -fsS --max-time 60 --retry 3 -o "sha1/$n.sha1" "$B$(dirname "$k")/$n.sha1"
done < selected.txt
python3 -I -B "$HERE/select_plan.py" pin "$OUT" "$RECIPE"
