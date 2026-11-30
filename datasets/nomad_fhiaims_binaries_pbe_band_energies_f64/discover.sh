#!/usr/bin/env bash
# Documentation of how entries.tsv was resolved (not part of download/build).
# Enumerates every public FHI-aims PBE band-structure entry authored by
# Bjoern Bieniek with keyset pagination (page_after_value), then applies the
# selection rule in scripts/select_entries.py. Output goes to
# $DATA_DIR/discovery/<id>/entries.tsv for comparison with the pinned file.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="nomad_fhiaims_binaries_pbe_band_energies_f64"
OUT="$DATA_ROOT/discovery/$DATASET_ID"
API="https://nomad-lab.eu/prod/v1/api/v1"
mkdir -p "$OUT/pages"
rm -f "$OUT"/pages/page_*.json

after=""
i=0
while :; do
  pa=""
  [[ -z "$after" ]] || pa=",\"page_after_value\":\"$after\""
  page="$OUT/pages/page_$(printf %03d "$i").json"
  curl --fail --silent --show-error --retry 5 --retry-delay 10 --retry-all-errors --max-time 600 \
    -H 'Content-Type: application/json' -X POST "$API/entries/query" \
    --data '{"query":{"results.method.simulation.program_name":"FHI-aims","authors.name":"Bjoern Bieniek","results.method.simulation.dft.xc_functional_names":"GGA_X_PBE","results.properties.available_properties":"band_structure_electronic"},"pagination":{"page_size":5000'"$pa"'},"required":{"include":["entry_id","mainfile","upload_id","results.material.chemical_formula_reduced","results.method.simulation.program_version"]}}' \
    --output "$page"
  after="$(python3 -I -c 'import json,sys; p=json.load(open(sys.argv[1]))["pagination"]; print(p.get("next_page_after_value") or "")' "$page")"
  i=$((i + 1))
  [[ -n "$after" ]] || break
done
python3 -I "$RECIPE_DIR/scripts/select_entries.py" "$OUT/pages" "$OUT/entries.tsv"
if cmp -s <(cut -f1-5 "$RECIPE_DIR/entries.tsv") "$OUT/entries.tsv"; then
  echo "discovery matches pinned entries.tsv"
else
  echo "discovery differs from pinned entries.tsv" >&2
  diff <(cut -f1-5 "$RECIPE_DIR/entries.tsv") "$OUT/entries.tsv" >&2 || true
  exit 1
fi
