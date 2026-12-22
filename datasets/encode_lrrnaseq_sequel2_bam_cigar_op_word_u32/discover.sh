#!/usr/bin/env bash
# One-off resolution of sources.tsv (already frozen in the recipe; download.sh
# does not run this). Fetches two ENCODE portal searches:
#   1. long-read RNA-seq GRCh38 pipeline alignments BAMs (172 objects on
#      2026-12-22), and
#   2. every released long-read RNA-seq raw-data file with its platform
#      (908 objects), because the alignments File objects carry no platform.
# It HEADs each candidate's public S3 URL to pin the ETag and size, then
# writes sources.tsv via scripts/select_files.py. Run from anywhere:
#   OUT_DIR=/tmp/x bash discover.sh
set -euo pipefail
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
OUT_DIR="${OUT_DIR:-/tmp/autocollect/encode_lrrnaseq_sequel2_bam_cigar_op_word_u32/discover}"
mkdir -p "$OUT_DIR/heads"
UA="openzl-public-datasets/1.0 (numeric dataset collection)"

Q='https://www.encodeproject.org/search/?type=File&file_format=bam&assay_title=long+read+RNA-seq&output_type=alignments&status=released&assembly=GRCh38&lab.title=ENCODE+Processing+Pipeline&limit=all&format=json'
F=''
for f in accession dataset assembly status biological_replicates technical_replicates file_size md5sum \
         cloud_metadata s3_uri submitted_file_name no_file_available date_created genome_annotation \
         biosample_ontology.term_name biosample_ontology.classification analysis_step_version.name \
         analysis_step_version.software_versions.version analysis_step_version.software_versions.software.name; do
  F="$F&field=$f"
done
curl -fsS -g --retry 5 --max-time 300 -A "$UA" -H 'Accept: application/json' -o "$OUT_DIR/aln.json" "$Q$F"

Q2='https://www.encodeproject.org/search/?type=File&assay_title=long+read+RNA-seq&status=released&output_category=raw+data&limit=all&format=json'
F2=''
for f in accession dataset platform.term_name file_format output_type biological_replicates status; do F2="$F2&field=$f"; done
curl -fsS -g --retry 5 --max-time 300 -A "$UA" -H 'Accept: application/json' -o "$OUT_DIR/raw.json" "$Q2$F2"

python3 -I - "$OUT_DIR/aln.json" <<'PY' > "$OUT_DIR/urls.tsv"
import json, sys
for f in json.load(open(sys.argv[1]))["@graph"]:
    print(f["accession"], (f.get("cloud_metadata") or {}).get("url", ""))
PY
while read -r acc url; do
  [[ -n "$url" ]] || continue
  [[ -s "$OUT_DIR/heads/$acc.hdr" ]] || curl -fsS -I --retry 5 --max-time 60 -A "$UA" -o "$OUT_DIR/heads/$acc.hdr" "$url"
done < "$OUT_DIR/urls.tsv"

python3 -I "$RECIPE_DIR/scripts/select_files.py" "$OUT_DIR/aln.json" "$OUT_DIR/raw.json" "$OUT_DIR/heads" "$RECIPE_DIR/sources.tsv"
