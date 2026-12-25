#!/usr/bin/env bash
# Documents how sources.tsv was resolved.  Not part of the acceptance path:
# download.sh reads the frozen sources.tsv and never re-runs the search.
# Frozen 2026-12-25: 3,212 search records -> 2,780 ENCODE4 pooled-
# pseudoreplicated IDR files (2,778 experiments) -> every 3rd by accession
# -> 927 files from 927 distinct experiments, 282,513,778 bytes of gzip.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
OUT_DIR="${1:-/tmp/autocollect/encode4_tf_chipseq_spp_idr_peak_signal_value_f64}"
mkdir -p "$OUT_DIR"

Q='https://www.encodeproject.org/search/?type=File&file_format=bed&output_type=IDR+thresholded+peaks'
Q+='&assay_title=TF+ChIP-seq&assembly=GRCh38&status=released&preferred_default=true&format=json&limit=all'
for f in accession dataset file_size md5sum biological_replicates target.label \
         biosample_ontology.term_name biosample_ontology.classification analyses.title \
         analysis_step_version.name status assembly output_type file_format file_format_type \
         assay_title lab.title preferred_default date_created href; do
  Q+="&field=$f"
done

curl -fsS --max-time 300 -H 'Accept: application/json' -o "$OUT_DIR/search.json" "$Q"
python3 -I "$RECIPE_DIR/scripts/select_files.py" "$OUT_DIR/search.json" --out "$OUT_DIR/sources.tsv"
echo "wrote $OUT_DIR/sources.tsv (copy to $RECIPE_DIR/sources.tsv to freeze)"
