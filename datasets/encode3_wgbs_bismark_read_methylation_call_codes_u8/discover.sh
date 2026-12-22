#!/usr/bin/env bash
# One-off resolution of sources.tsv (already frozen in the recipe; download.sh
# does not run this). Fetches the ENCODE portal search JSON with the pinned
# filters, HEADs the public S3 URL of every BAM, and writes sources.tsv via
# scripts/select_files.py (single-end Bismark/Bowtie1 branch only, lowest
# accession per experiment). Run from anywhere:
#   OUT_DIR=/tmp/x bash discover.sh
set -euo pipefail
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
OUT_DIR="${OUT_DIR:-/tmp/autocollect/encode3_wgbs_bismark_read_methylation_call_codes_u8/discover}"
mkdir -p "$OUT_DIR/heads"
UA="openzl-public-datasets/1.0 (numeric dataset collection)"

Q='https://www.encodeproject.org/search/?type=File&assay_title=WGBS&file_format=bam&status=released&analyses.pipeline_award_rfas=ENCODE3&assembly=GRCh38&limit=all&format=json'
F=''
for f in accession file_format output_type assay_title assembly status dataset biological_replicates \
         technical_replicates file_size md5sum cloud_metadata submitted_file_name lab.title award.rfa \
         analyses.pipeline_award_rfas biosample_ontology.term_name biosample_ontology.classification \
         mapped_run_type mapped_read_length \
         analysis_step_version.software_versions.version analysis_step_version.software_versions.software.name; do
  F="$F&field=$f"
done
curl -fsS -g --retry 5 --max-time 300 -A "$UA" -H 'Accept: application/json' -o "$OUT_DIR/search.json" "$Q$F"

python3 -I - "$OUT_DIR/search.json" <<'PY' > "$OUT_DIR/urls.tsv"
import json, sys
for f in json.load(open(sys.argv[1]))["@graph"]:
    if f.get("mapped_run_type") == "single-ended":
        print(f["accession"], (f.get("cloud_metadata") or {}).get("url", ""))
PY
while read -r acc url; do
  [[ -n "$url" ]] || continue
  [[ -s "$OUT_DIR/heads/$acc.hdr" ]] || curl -fsS -I --retry 5 --max-time 60 -A "$UA" -o "$OUT_DIR/heads/$acc.hdr" "$url"
done < "$OUT_DIR/urls.tsv"

python3 -I "$RECIPE_DIR/scripts/select_files.py" "$OUT_DIR/search.json" "$OUT_DIR/heads" "$RECIPE_DIR/sources.tsv"
