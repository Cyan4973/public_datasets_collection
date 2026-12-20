#!/usr/bin/env bash
# Independent re-derivation from the downloaded members (separate decode
# path), byte-exact comparison with every sample, lattice / range /
# per-record monotonicity / reach-endpoint / degeneracy checks, and
# manifest sample_count / total_size_bytes agreement.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
DATASET_ID="usgs_nhd_hu8_flowline_route_measure_f64"
LOG_DIR="$REPO_ROOT/$DATA_DIR/logs/$DATASET_ID"

mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/verify.$RUN_TS.log" "$LOG_DIR/verify.latest.log") 2>&1
echo "[$(date -Is)] verify start dataset=$DATASET_ID"

read -r EXP_SAMPLES EXP_BYTES < <(python3 -I -c '
import sys, tomllib
m = tomllib.load(open(sys.argv[1], "rb"))
s = [x for x in m["series"] if x.get("role") == "primary"]
assert len(s) == 1
print(s[0]["sample_count"], s[0]["total_size_bytes"])
' "$RECIPE_DIR/manifest.toml")

python3 -I "$RECIPE_DIR/scripts/nhd_flowline_m.py" verify \
  --repo-root "$REPO_ROOT" --data-dir "$DATA_DIR" --sources "$RECIPE_DIR/sources.tsv" \
  --expect-samples "$EXP_SAMPLES" --expect-bytes "$EXP_BYTES"

echo "[$(date -Is)] verify done dataset=$DATASET_ID"
