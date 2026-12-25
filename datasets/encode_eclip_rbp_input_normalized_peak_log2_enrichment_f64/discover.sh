#!/usr/bin/env bash
# Documents how sources.tsv was resolved.  Not part of the acceptance path:
# download.sh reads the frozen sources.tsv and never re-runs the search.
# Frozen 2026-12-24: 756 GRCh38 eCLIP bed records -> 446 per-replicate
# input-normalized narrowPeak files (K562 240 + HepG2 206, 223 experiments x
# rep 1/2, ENCODE3 step eclip-normalization-step-v-1-0 only) = 695,922,189
# gzip bytes.  The 54 ENCODE4 (encode4-eclip-normalization-step-v-1-0) files
# were dropped at repair as a different implementation / print format /
# stored-order regime; sources.tsv was filtered, not re-queried.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
OUT_DIR="${1:-/tmp/autocollect/encode_eclip_rbp_input_normalized_peak_log2_enrichment_f64}"
mkdir -p "$OUT_DIR"

Q='https://www.encodeproject.org/search/?type=File&file_format=bed&assay_title=eCLIP&assembly=GRCh38&status=released'
Q+='&format=json&limit=all'
for f in accession file_size md5sum dataset biological_replicates technical_replicates \
         biosample_ontology.term_name output_type file_format file_format_type lab.title \
         cloud_metadata.url status assembly target.label analysis_step_version.name date_created; do
  Q+="&field=$f"
done

curl --globoff -fsS --max-time 300 -H 'Accept: application/json' -o "$OUT_DIR/search.json" "$Q"
python3 -I "$RECIPE_DIR/scripts/select_files.py" "$OUT_DIR/search.json" --out "$OUT_DIR/sources.tsv"
echo "wrote $OUT_DIR/sources.tsv (copy to $RECIPE_DIR/sources.tsv to freeze)"
