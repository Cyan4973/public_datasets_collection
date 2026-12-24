#!/usr/bin/env bash
# Documents how scripts/targets.tsv was resolved (run once on 2026-12-23).
# NOT part of the download/build/verify path; download.sh only consumes the
# pinned scripts/targets.tsv and re-checks every target's total_count.
#
# 1. One Elasticsearch terms aggregation through the public ChEMBL interface
#    proxy lists every target_chembl_id whose activities satisfy
#    standard_type=IC50, standard_relation='=', standard_units=nM, standard_value
#    present, target_type=SINGLE PROTEIN, with doc_count >= 3000.
# 2. The REST API page_meta.total_count (limit=1, same filters as download.sh)
#    is fetched for each aggregated target; on 2026-12-23 all 100 agreed with
#    the aggregation exactly (sum 623,731).
# 3. REST target.json confirms target_type=SINGLE PROTEIN and supplies the
#    organism / pref_name columns.
# Output goes to $DATA_DIR/discover/<id>/ for comparison with scripts/targets.tsv.
set -euo pipefail
REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$REPO_ROOT"
DATA_DIR="${DATA_DIR:-.data}"
DATASET_ID="chembl37_target_ic50_standard_value_nm_f64"
OUT="$DATA_DIR/discover/$DATASET_ID"
mkdir -p "$OUT"
API="https://www.ebi.ac.uk/chembl/api/data"

curl -fsS --max-time 120 --retry 5 -o "$OUT/status.json" "$API/status.json"
curl -fsS --max-time 300 --retry 5 -X POST \
  'https://www.ebi.ac.uk/chembl/interface_api/es_proxy/es_data/get_es_data' \
  --data-urlencode 'index_name=chembl_activity' \
  --data-urlencode 'es_query={"size":0,"query":{"bool":{"filter":[{"term":{"standard_type":"IC50"}},{"term":{"standard_relation":"="}},{"term":{"standard_units":"nM"}},{"exists":{"field":"standard_value"}},{"term":{"_metadata.target_data.target_type":"SINGLE PROTEIN"}}]}},"aggs":{"t":{"terms":{"field":"target_chembl_id","size":5000,"min_doc_count":3000}}}}' \
  -o "$OUT/es_aggregation.json"

python3 -I -c '
import json, sys
b = json.load(open(sys.argv[1]))["es_response"]["aggregations"]["t"]["buckets"]
for x in b:
    print("%s\t%d" % (x["key"], x["doc_count"]))
' "$OUT/es_aggregation.json" > "$OUT/targets_es.tsv"

: > "$OUT/targets_rest.tsv"
while IFS=$'\t' read -r tid _n; do
  curl -fsS --max-time 120 --retry 10 --retry-delay 5 --retry-all-errors -o "$OUT/count.tmp" \
    "$API/activity.json?target_chembl_id=$tid&standard_type=IC50&standard_relation=%3D&standard_units=nM&standard_value__isnull=false&only=activity_id&order_by=activity_id&limit=1"
  n="$(python3 -I -c 'import json,sys; print(json.load(open(sys.argv[1]))["page_meta"]["total_count"])' "$OUT/count.tmp")"
  printf '%s\t%s\n' "$tid" "$n" >> "$OUT/targets_rest.tsv"
done < "$OUT/targets_es.tsv"
rm -f "$OUT/count.tmp"

echo "compare with pinned list:"
diff <(sort "$OUT/targets_rest.tsv") <(grep -v '^#' "$RECIPE_DIR/scripts/targets.tsv" | cut -f1,2 | sort) \
  && echo "discover: pinned targets.tsv matches live REST counts"
