#!/usr/bin/env bash
# Regenerate sources.tsv (documentation of how the pinned product list was
# resolved; download.sh does NOT run this).
#
# 1. Fetch the TNF collection inventory (collection_maven_rose_raw_data_l0_tnf_1.33.csv,
#    1,167 LIDVIDs, all version 1.0).
# 2. Sort the LIDs and keep every second one (positions 0, 2, 4, ...): 584
#    products evenly spread over 2016-02 .. 2025-12.
# 3. HEAD each product's .xml label and .dat file and record Content-Length.
#
# Usage: bash scripts/discover.sh <out.tsv>   (run from a scratch directory)
set -euo pipefail
OUT="${1:?usage: discover.sh <out.tsv>}"
BASE="https://pds-ppi.igpp.ucla.edu/data/maven-rose-raw/data/tnf"
CSV_URL="$BASE/collection_maven_rose_raw_data_l0_tnf_1.33.csv"
UA="openzl-public-datasets-maven-rose-tnf/1.0"
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT

curl -fsS --max-time 120 --user-agent "$UA" -o "$TMP/inv.csv" "$CSV_URL"
tr -d '\r' < "$TMP/inv.csv" | sed -n 's/^P,urn:nasa:pds:maven\.rose\.raw:data\.tnf:\(mvn_rse_l0_tnf_[0-9]\{8\}t[0-9]\{6\}\)::1\.0$/\1/p' \
  | sort > "$TMP/lids.txt"
echo "inventory_products=$(wc -l < "$TMP/lids.txt")" >&2
awk 'NR % 2 == 1' "$TMP/lids.txt" > "$TMP/sel.txt"
echo "selected=$(wc -l < "$TMP/sel.txt")" >&2

head_len() {
  curl -fsSI --max-time 60 --retry 5 --retry-delay 3 --user-agent "$UA" "$1" \
    | tr -d '\r' | awk 'tolower($1) == "content-length:" {print $2}' | tail -1
}

printf 'product_id\trel_stem\txml_bytes\tdat_bytes\n' > "$OUT"
while read -r lid; do
  ts="${lid#mvn_rse_l0_tnf_}"          # 20160219t151033
  y="${ts:0:4}"; m="${ts:4:2}"
  stem="$y/$m/mvn_rse_l0_tnf_${ts:0:8}T${ts:9:6}_v01_r00"
  xb="$(head_len "$BASE/$stem.xml")"
  db="$(head_len "$BASE/$stem.dat")"
  [[ -n "$xb" && -n "$db" ]] || { echo "FATAL HEAD failed for $stem" >&2; exit 1; }
  printf '%s\t%s\t%s\t%s\n' "$lid" "$stem" "$xb" "$db" >> "$OUT"
done < "$TMP/sel.txt"
echo "wrote $OUT rows=$(($(wc -l < "$OUT") - 1))" >&2
