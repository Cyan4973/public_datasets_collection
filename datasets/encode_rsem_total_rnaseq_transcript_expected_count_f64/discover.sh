#!/usr/bin/env bash
# Documents how sources.tsv was resolved.  Not part of the acceptance path:
# download.sh reads the frozen sources.tsv and never re-runs the search.
# Frozen 2026-12-24: 2035 search records -> 1022 RSEM files -> 673 experiments
# -> 219 biosample terms -> every 3rd by experiment accession -> 73 files
# (2,293,548,586 bytes).
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
OUT_DIR="${1:-/tmp/autocollect/encode_rsem_total_rnaseq_transcript_expected_count_f64}"
mkdir -p "$OUT_DIR"

Q='https://www.encodeproject.org/search/?type=File&output_type=transcript+quantifications&file_format=tsv'
Q+='&assembly=GRCh38&status=released&lab.title=ENCODE+Processing+Pipeline&assay_title=total+RNA-seq'
Q+='&genome_annotation=V29&format=json&limit=all'
for f in accession file_size md5sum dataset biological_replicates technical_replicates \
         biosample_ontology.term_name biosample_ontology.classification analyses.title \
         analysis_step_version.software_versions.software.title analysis_step_version.name \
         cloud_metadata.url lab status assembly output_type file_format assay_title genome_annotation; do
  Q+="&field=$f"
done

curl -fsS --max-time 300 -H 'Accept: application/json' -o "$OUT_DIR/search.json" "$Q"
python3 -I "$RECIPE_DIR/scripts/select_files.py" "$OUT_DIR/search.json" --stride 3 --out "$OUT_DIR/sources.tsv"
echo "wrote $OUT_DIR/sources.tsv (copy to $RECIPE_DIR/sources.tsv to freeze)"
