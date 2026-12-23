#!/usr/bin/env bash
# Authoring-time discovery (run 2026-12-22; NOT part of download/build).
# Reproduces screen.tsv and sources.tsv from small anonymous requests only:
#   1. ListObjectsV2 over derivative/ga_ls_wo_fq_myear_3/2-1-0/;
#   2. a 64 KiB prefix of each 1987--P39Y *_count_clear.tif key (IFD chain,
#      tile tables and, for nearly every file, the whole 200x200 IFD4
#      overview tile); when the IFD4 tile ends beyond 64 KiB, that tile alone
#      is range-fetched as well;
#   3. the producer's .sha1 sidecar of each selected tile.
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
  url="${B}?list-type=2&prefix=derivative/ga_ls_wo_fq_myear_3/2-1-0/&max-keys=1000"
  if [ -n "$tok" ]; then
    url="$url&continuation-token=$(python3 -I -c 'import sys,urllib.parse;print(urllib.parse.quote(sys.argv[1],safe=""))' "$tok")"
  fi
  curl -fsS --max-time 120 --retry 5 "$url" -o "list_$i.xml"
  tok=$(python3 -I -c 'import re,sys;m=re.search(r"<NextContinuationToken>(.*?)</NextContinuationToken>",open(sys.argv[1]).read());print(m.group(1) if m else "")' "list_$i.xml")
  [ -n "$tok" ] || break
done

grep -ho '<Key>[^<]*_final_count_clear.tif</Key>' list_*.xml | sed 's/<[^>]*>//g' | sort > keys.txt
echo "count_clear_keys=$(wc -l < keys.txt)"
xargs -P 16 -I{} sh -c 'f=hdrs/$(basename "{}" .tif).hdr; [ -s "$f" ] || curl -fsS --max-time 60 --retry 3 -r 0-65535 -o "$f" "'"$B"'{}"' < keys.txt

# IFD4 tile beyond the 64 KiB prefix -> fetch that tile alone
python3 -I -B - "$HERE" <<'PY' > ovjobs.txt
import os, sys
sys.path.insert(0, sys.argv[1])
import select_plan, wocount_cog
for key in open("keys.txt").read().split():
    d = open(f"hdrs/{os.path.basename(key)[:-4]}.hdr", "rb").read()
    lay = wocount_cog.layout(d, select_plan.OV_IFD, check_ranges=False)
    o, c = lay["offsets"][0], lay["counts"][0]
    if o + c > len(d):
        print(key, o, c)
PY
echo "extra_overview_fetches=$(wc -l < ovjobs.txt)"
xargs -P 16 -L1 sh -c 'f=ov/$(basename "$0" .tif).ov4; [ -s "$f" ] || curl -fsS --max-time 60 --retry 3 -r "$1-$(($1+$2-1))" -o "$f" "'"$B"'$0"' < ovjobs.txt

python3 -I -B "$HERE/select_plan.py" select "$OUT" "$RECIPE"
while read -r k; do
  n="$(basename "$k" _count_clear.tif)"
  [ -s "sha1/$n.sha1" ] || curl -fsS --max-time 60 --retry 3 -o "sha1/$n.sha1" "$B$(dirname "$k")/$n.sha1"
done < selected.txt
python3 -I -B "$HERE/select_plan.py" pin "$OUT" "$RECIPE"
