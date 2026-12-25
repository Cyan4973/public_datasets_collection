#!/usr/bin/env bash
# Documentation of how sources.tsv was resolved (not run by the pipeline).
# Pages the GDC /files listing for open TCGA "miRNA Expression Quantification"
# files (1,000 rows per page, sorted by file_id; ~1 min per page) and re-runs
# the deterministic selection; the result is diffed against sources.tsv.
# Authoring run (2026-12-24, GDC Data Release 46.0): 11,441 listed files ->
# 9,879 selected over 32 projects (TCGA-GBM has no miRNA-Seq quantifications).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="gdc_tcga_mirnaseq_mirna_reads_per_million_f64"
OUT="$DATA_ROOT/discovery/$DATASET_ID"
mkdir -p "$OUT"

FILTER='{"op":"and","content":[{"op":"=","content":{"field":"data_type","value":"miRNA Expression Quantification"}},{"op":"=","content":{"field":"access","value":"open"}},{"op":"=","content":{"field":"cases.project.program.name","value":"TCGA"}}]}'
FIELDS="file_id,file_name,file_size,md5sum,data_release,access,platform,experimental_strategy,data_format,analysis.workflow_type,cases.case_id,cases.submitter_id,cases.project.project_id,cases.samples.submitter_id,cases.samples.sample_type,cases.samples.portions.analytes.aliquots.submitter_id"
rm -f "$OUT"/page_*.json
from=0
while :; do
  page="$OUT/page_$(printf %05d "$from").json"
  curl --http1.1 --fail --silent --show-error --max-time 300 --retry 3 --retry-delay 10 \
    -X POST -H 'Content-Type: application/json' "https://api.gdc.cancer.gov/files" \
    -d "{\"filters\":$FILTER,\"fields\":\"$FIELDS\",\"size\":1000,\"from\":$from,\"sort\":\"file_id:asc\",\"format\":\"JSON\"}" \
    -o "$page"
  read -r n total < <(python3 -I -c 'import json,sys; d=json.load(open(sys.argv[1]))["data"]; print(len(d["hits"]), d["pagination"]["total"])' "$page")
  echo "page from=$from hits=$n total=$total"
  from=$((from + 1000))
  (( n > 0 && from < total )) || break
done
python3 -I "$RECIPE_DIR/scripts/select_sources.py" --out "$OUT/sources.rediscovered.tsv" "$OUT"/page_*.json
if cmp -s "$OUT/sources.rediscovered.tsv" "$RECIPE_DIR/sources.tsv"; then
  echo "rediscovered selection identical to sources.tsv"
else
  echo "rediscovered selection differs from sources.tsv (GDC release drift?)"
fi
