#!/usr/bin/env bash
# Documents how population_ids.txt was resolved (run 2026-12-21, 34,311 entries,
# sha256 42119043ef767a3c96f35758c56c8fc87a6ef90f96c882f1f7cda1e1854eb5ad).
# Not called by download.sh: the PDB grows weekly, so the recipe uses the pinned
# list. Re-running this writes a fresh list to /tmp for comparison only.
set -euo pipefail
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
OUT="${1:-/tmp/pdbredo_dssp_population_ids.txt}"
curl -sS -X POST -H 'Content-Type: application/json' \
  --data @"$RECIPE_DIR/rcsb_query.json" \
  https://search.rcsb.org/rcsbsearch/v2/query -o "$OUT.json"
python3 -I -c '
import json, sys
d = json.load(open(sys.argv[1]))
ids = sorted(r["identifier"].lower() for r in d["result_set"])
assert len(ids) == d["total_count"], (len(ids), d["total_count"])
open(sys.argv[2], "w").write("\n".join(ids) + "\n")
print("total_count", d["total_count"])
' "$OUT.json" "$OUT"
sha256sum "$OUT"
