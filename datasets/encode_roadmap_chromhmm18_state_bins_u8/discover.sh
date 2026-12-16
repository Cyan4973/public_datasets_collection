#!/usr/bin/env bash
# Documents how sources.tsv was resolved (2026-12-16).  Not part of the
# acceptance path: download.sh reads the frozen sources.tsv and never re-runs
# the search.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
OUT_DIR="${1:-/tmp/autocollect/encode_roadmap_chromhmm18_state_bins_u8}"
COUNT="${SELECT_COUNT:-40}"
mkdir -p "$OUT_DIR"

Q='https://www.encodeproject.org/search/?type=Annotation&annotation_type=chromatin+state'
Q+='&award.project=Roadmap&status=released&limit=all&format=json'
for f in accession description files aliases annotation_type biosample_ontology.term_name; do
  Q+="&field=$f"
done

curl -fsS --max-time 300 -H 'Accept: application/json' -o "$OUT_DIR/search.json" "$Q"
python3 -I "$RECIPE_DIR/scripts/select_files.py" "$OUT_DIR/search.json" \
  --count "$COUNT" --out "$OUT_DIR/sources.tsv"
echo "wrote $OUT_DIR/sources.tsv (copy to $RECIPE_DIR/sources.tsv to freeze)"
