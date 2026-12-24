#!/usr/bin/env bash
# Documents how files.tsv was resolved (not part of download/build/verify).
# Walks the 17 data_raw_env/sol_XXXX_YYYY/ Apache listings and every
# sol_NNNN/ listing under them (1,862 sol directories on 2026-12-24), keeps
# the WE__<sol>___________ESD_RDS_________________J<nn>.CSV entries (1,860),
# lets scripts/select_files.py pick every STRIDE-th sol, fetches only the
# picked products' PDS4 XML labels, and writes files.tsv into the scratch
# directory (copy it into the recipe to re-pin).
# Usage: bash discover.sh /tmp/autocollect/<id>/discover
set -euo pipefail
OUT="${1:?scratch dir}"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
BASE="https://atmos.nmsu.edu/PDS/data/PDS4/Mars2020/mars2020_meda/data_raw_env"
UA="openzl-public-datasets-m2020-meda-rds/1.0"
mkdir -p "$OUT/lists" "$OUT/labels"
curl -fsS --max-time 60 --retry 3 -A "$UA" "$BASE/" -o "$OUT/top.html"
grep -oE 'href="sol_[0-9]{4}_[0-9]{4}/"' "$OUT/top.html" | cut -d'"' -f2 | tr -d / > "$OUT/ranges.txt"
echo "range folders: $(wc -l < "$OUT/ranges.txt")"
: > "$OUT/lists.cfg"
while read -r r; do
  curl -fsS --max-time 60 --retry 3 -A "$UA" "$BASE/$r/" -o "$OUT/r_$r.html"
  for s in $(grep -oE 'href="sol_[0-9]{4}/"' "$OUT/r_$r.html" | cut -d'"' -f2 | tr -d /); do
    printf 'url = "%s/%s/%s/"\noutput = "%s/lists/%s__%s.html"\n' "$BASE" "$r" "$s" "$OUT" "$r" "$s"
  done >> "$OUT/lists.cfg"
done < "$OUT/ranges.txt"
curl -fsS --parallel --parallel-max 8 --retry 3 --max-time 60 -A "$UA" --config "$OUT/lists.cfg"
: > "$OUT/rds_list.txt"
for f in "$OUT"/lists/*.html; do
  b="$(basename "$f" .html)"
  sed 's/<[^>]*>/ /g' "$f" | awk -v b="$b" '$1 ~ /_ESD_RDS_+J[0-9][0-9]\.CSV$/ {print b, $1, $(NF-1)}' >> "$OUT/rds_list.txt"
done
echo "sol dirs: $(ls "$OUT/lists" | wc -l)  ESD_RDS csv entries: $(wc -l < "$OUT/rds_list.txt")"
python3 -I "$RECIPE_DIR/scripts/select_files.py" pick "$OUT"
awk -v B="$BASE" -v O="$OUT" '{x=$3; sub(/\.CSV$/,".xml",x);
  printf "url = \"%s/%s/%s/%s\"\noutput = \"%s/labels/%s\"\n", B, $1, $2, x, O, x}' \
  "$OUT/picked.txt" > "$OUT/labels.cfg"
curl -fsS --parallel --parallel-max 8 --retry 3 --max-time 60 -A "$UA" --config "$OUT/labels.cfg"
python3 -I "$RECIPE_DIR/scripts/select_files.py" finalize "$OUT"
