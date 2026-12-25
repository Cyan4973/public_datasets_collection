#!/usr/bin/env bash
# Documents how sources.tsv was resolved.  Not part of the acceptance path:
# download.sh reads the frozen sources.tsv and never re-runs the search.
# Frozen 2026-12-25: 4,380 search records -> 1,458 preferred-default
# dnase-peak-calling-step-v-1-0 files (one per experiment, 1,559,983,359 bytes)
# -> every 8th by accession -> 183 files, 212,906,484 bytes.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
OUT_DIR="${1:-/tmp/autocollect/encode4_dnase_hotspot2_peak_density_signal_f64}"
mkdir -p "$OUT_DIR"

Q='https://www.encodeproject.org/search/?type=File&file_format=bed&file_format_type=narrowPeak'
Q+='&assay_title=DNase-seq&assembly=GRCh38&status=released&output_type=peaks'
Q+='&lab.title=ENCODE+Processing+Pipeline&format=json&limit=all'
for f in accession dataset file_size md5sum cloud_metadata.url biological_replicates \
         biosample_ontology.term_name biosample_ontology.classification analyses.title \
         analysis_step_version.name status assembly output_type file_format file_format_type \
         assay_title lab.title preferred_default date_created; do
  Q+="&field=$f"
done

curl -fsS --max-time 300 -H 'Accept: application/json' -o "$OUT_DIR/search.json" "$Q"
python3 -I "$RECIPE_DIR/scripts/select_files.py" "$OUT_DIR/search.json" --out "$OUT_DIR/sources.tsv"
echo "wrote $OUT_DIR/sources.tsv (copy to $RECIPE_DIR/sources.tsv to freeze)"
