#!/usr/bin/env bash
# Documents how sources.tsv was resolved.  Not part of the acceptance path:
# download.sh reads the frozen sources.tsv and never re-runs the search.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
OUT_DIR="${1:-/tmp/autocollect/encode_atac_fold_change_signal_f32}"
COUNT="${SELECT_COUNT:-50}"
mkdir -p "$OUT_DIR"

Q='https://www.encodeproject.org/search/?type=File&file_format=bigWig&assay_title=ATAC-seq'
Q+='&output_type=fold+change+over+control&assembly=GRCh38&status=released'
Q+='&lab.title=ENCODE+Processing+Pipeline&format=json&limit=all'
for f in accession file_size md5sum dataset biological_replicates technical_replicates \
         biosample_ontology.term_name biosample_ontology.classification analyses.title \
         analysis_step_version cloud_metadata.url lab status assembly output_type file_format; do
  Q+="&field=$f"
done

curl -fsS --max-time 300 -H 'Accept: application/json' -o "$OUT_DIR/search.json" "$Q"
python3 -I "$RECIPE_DIR/scripts/select_files.py" "$OUT_DIR/search.json" \
  --count "$COUNT" --out "$OUT_DIR/sources.tsv"
echo "wrote $OUT_DIR/sources.tsv (copy to $RECIPE_DIR/sources.tsv to freeze)"
