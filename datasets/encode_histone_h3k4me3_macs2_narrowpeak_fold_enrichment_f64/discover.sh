#!/usr/bin/env bash
# Documents how sources.tsv was resolved.  Not part of the acceptance path:
# download.sh reads the frozen sources.tsv and never re-runs the search.
# Frozen 2026-12-24: 718 search records -> 522 ENCODE4 MACS2
# pseudoreplicate-overlap narrowPeak files -> 522 experiments (one file each)
# -> 435,831,658 bytes.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
OUT_DIR="${1:-/tmp/autocollect/encode_histone_h3k4me3_macs2_narrowpeak_fold_enrichment_f64}"
mkdir -p "$OUT_DIR"

Q='https://www.encodeproject.org/search/?type=File&file_format=bed&file_format_type=narrowPeak'
Q+='&assay_title=Histone+ChIP-seq&output_type=pseudoreplicated+peaks&assembly=GRCh38&status=released'
Q+='&lab.title=ENCODE+Processing+Pipeline&target.label=H3K4me3&preferred_default=true&format=json&limit=all'
for f in accession dataset file_size md5sum cloud_metadata.url biological_replicates technical_replicates \
         target.label biosample_ontology.term_name biosample_ontology.classification analyses.title \
         analysis_step_version.name analysis_step_version.software_versions.software.title \
         analysis_step_version.software_versions.version status assembly output_type file_format \
         file_format_type assay_title lab.title preferred_default date_created; do
  Q+="&field=$f"
done

curl -fsS --max-time 300 -H 'Accept: application/json' -o "$OUT_DIR/search.json" "$Q"
python3 -I "$RECIPE_DIR/scripts/select_files.py" "$OUT_DIR/search.json" --out "$OUT_DIR/sources.tsv"
echo "wrote $OUT_DIR/sources.tsv (copy to $RECIPE_DIR/sources.tsv to freeze)"
