#!/usr/bin/env bash
# Documents how population_ids.txt was resolved (run 2026-12-22: 81,905 entries,
# sha256 e17739007e5351f8c443b6d87c0dba1771fcb77161d8b5a283a3aaf4471b20d3).
# Query (rcsb_query.json): exptl.method = X-RAY DIFFRACTION AND
# rcsb_entry_info.resolution_combined in [1.8, 2.8] A AND
# rcsb_entry_info.deposited_atom_count in [3000, 60000]; experimental entries,
# return_all_hits. Not called by download.sh: the PDB grows weekly, so the
# recipe uses the pinned list. Re-running writes a fresh list to /tmp for
# comparison only.
set -euo pipefail
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
OUT="${1:-/tmp/pdbredo_bfactor_population_ids.txt}"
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
