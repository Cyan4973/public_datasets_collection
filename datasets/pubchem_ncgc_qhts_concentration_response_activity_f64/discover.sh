#!/usr/bin/env bash
# Re-run the author-time AID selection (not part of the download/build path).
# Fetches small metadata only: the NCGC AID list, PUG REST summaries and
# descriptions, range-zip tails and the first 400 KB of each candidate member
# (about 30 MB in total), then prints the qualifying AIDs and the pinned
# every-second subset in aids.tsv format.
#   usage: bash discover.sh [SCRATCH_DIR]   (default /tmp/pubchem_ncgc_qhts_discover)
set -euo pipefail
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
S="${1:-/tmp/pubchem_ncgc_qhts_discover}"
PUG="https://pubchem.ncbi.nlm.nih.gov/rest/pug/assay"
BASE="https://ftp.ncbi.nlm.nih.gov/pubchem/Bioassay/CSV/Data"
D="python3 -I $RECIPE_DIR/scripts/discover.py"
mkdir -p "$S/summ" "$S/desc" "$S/tails" "$S/pre"
get() { curl -sS -L --retry 5 --retry-all-errors --max-time 300 -o "$2" "$1"; }

get "$PUG/sourceall/NCGC/aids/TXT" "$S/ncgc_aids.txt"
split -l 150 -d "$S/ncgc_aids.txt" "$S/summ/chunk_"
for f in "$S"/summ/chunk_??; do get "$PUG/aid/$(paste -sd, "$f")/summary/JSON" "$f.json"; sleep 0.5; done
$D big --summ-dir "$S/summ" --out "$S/big.txt"
n=0
while read -r ids; do get "$PUG/aid/$ids/description/JSON" "$S/desc/b$n.json"; n=$((n + 1)); sleep 0.5; done \
  < <(paste -sd, "$S/big.txt" | tr ',' '\n' | paste -d, - - - - - - - - - - - - - - - - - - - -)
$D columns --summ-dir "$S/summ" --desc-dir "$S/desc" --big "$S/big.txt" --out "$S/cols.tsv"
for z in $(cut -f2 "$S/cols.tsv" | sort -u); do
  curl -sS -r -262144 -D "$S/tails/$z.hdr" -o "$S/tails/$z.tail" "$BASE/$z"
done
$D members --cols "$S/cols.tsv" --tails "$S/tails" --out "$S/members.tsv"
while IFS=$'\t' read -r aid z name lho csize usize crc; do
  curl -sS -r "$lho-$((lho + 400000 + 1023))" -o "$S/pre/$aid.bin" "$BASE/$z" </dev/null
done < "$S/members.tsv"
$D select --cols "$S/cols.tsv" --members "$S/members.tsv" --pre "$S/pre"
