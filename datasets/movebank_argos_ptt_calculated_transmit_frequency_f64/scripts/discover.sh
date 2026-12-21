#!/usr/bin/env bash
# Documentation of how scripts/studies.tsv was resolved (2026-12-20). Not part of download/build/verify.
# Usage: scripts/discover.sh <scratch_dir>   (metadata + small range GETs only, ~20 MB)
#  1. DSpace discover query=argos (313 items) -> item uuid, handle, dc.rights
#  2. ORIGINAL bundle listing of every 'CC0 1.0 Universal' item (279) -> CSV bitstreams (uuid, size, MD5)
#  3. 4 KB header range of every data CSV -> 43 CSVs carry an 'argos:calcul-freq' column
#  4. three 128 KB ranges (start, middle, end) of each of the 43 -> token form + achieved lattice
#  5. scripts/discover_classify.py prints the per-study classification used to pin studies.tsv
set -euo pipefail
OUT="${1:?scratch dir}"
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
API="https://datarepository.movebank.org/server/api"
mkdir -p "$OUT/bundles" "$OUT/heads" "$OUT/rng"
cd "$OUT"
for p in 0 1 2 3; do
  curl -fsS --retry 3 --max-time 120 "$API/discover/search/objects?query=argos&dsoType=ITEM&size=100&page=$p" -o "d$p.json"
done
python3 -I - <<'EOF'
import json
rows = []
for p in range(4):
    for o in json.load(open(f"d{p}.json"))["_embedded"]["searchResult"]["_embedded"]["objects"]:
        io = o["_embedded"]["indexableObject"]
        rights = "|".join(x["value"] for x in io["metadata"].get("dc.rights", []))
        rows.append("\t".join([io["uuid"], io["handle"], rights, io["name"]]))
open("items.tsv", "w").write("\n".join(rows) + "\n")
EOF
awk -F'\t' '$3=="CC0 1.0 Universal"{print $1}' items.tsv | xargs -P 8 -I{} sh -c \
  'test -s bundles/{}.json || curl -fsS --retry 3 --max-time 90 "'"$API"'/core/items/{}/bundles?embed=bitstreams&size=50" -o bundles/{}.json'
python3 -I - <<'EOF'
import glob, json, os
out = []
for f in glob.glob("bundles/*.json"):
    for b in json.load(open(f))["_embedded"]["bundles"]:
        if b["name"] != "ORIGINAL":
            continue
        for s in b["_embedded"]["bitstreams"]["_embedded"]["bitstreams"]:
            n = s["name"]
            if n.lower().endswith(".csv") and "reference" not in n.lower():
                out.append("\t".join([os.path.basename(f)[:-5], s["uuid"], str(s["sizeBytes"]),
                                      s["checkSum"]["checkSumAlgorithm"], s["checkSum"]["value"], n]))
open("csvs.tsv", "w").write("\n".join(out) + "\n")
EOF
cut -f2 csvs.tsv | xargs -P 8 -I{} sh -c \
  'test -s heads/{} || curl -fsSL --retry 3 --max-time 60 -r 0-4095 "'"$API"'/core/bitstreams/{}/content" -o heads/{}'
for u in $(grep -l "argos:calcul-freq" heads/* | xargs -n1 basename); do grep -P "\t$u\t" csvs.tsv; done > argos_csvs.tsv
while IFS=$'\t' read -r it u sz alg md5 name; do
  for k in 0 1 2; do
    s=$(( (sz - 131072) * k / 2 )); [ "$s" -lt 0 ] && s=0
    test -s "rng/$u.$k" || curl -fsSL --retry 3 --max-time 60 -r "$s-$((s + 131071))" "$API/core/bitstreams/$u/content" -o "rng/$u.$k"
  done
done < argos_csvs.tsv
python3 -I "$HERE/discover_classify.py" "$OUT"
