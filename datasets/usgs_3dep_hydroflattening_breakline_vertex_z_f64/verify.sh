#!/usr/bin/env bash
# Independent re-derivation: record offsets from the .shx index (not the
# sequential .shp walk used by build), array-module decode, byte-exact
# comparison with each sample, per-file .prj metre check, value-range,
# lattice-regime, fill (top value < 80%), distinct (>= 20), size, sha256 and
# duplicate checks, and manifest sample_count / total_size_bytes agreement.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
DATASET_ID="usgs_3dep_hydroflattening_breakline_vertex_z_f64"
LOG_DIR="$REPO_ROOT/$DATA_DIR/logs/$DATASET_ID"
REGIME="$(cat "$RECIPE_DIR/regime.txt")"

mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/verify.$RUN_TS.log" "$LOG_DIR/verify.latest.log") 2>&1
echo "[$(date -Is)] verify start dataset=$DATASET_ID regime=$REGIME"

read -r EXP_SAMPLES EXP_BYTES < <(python3 -I -c '
import sys, tomllib
m = tomllib.load(open(sys.argv[1], "rb"))
s = [x for x in m["series"] if x.get("role") == "primary"]
assert len(s) == 1
print(s[0]["sample_count"], s[0]["total_size_bytes"])
' "$RECIPE_DIR/manifest.toml")

python3 -I "$RECIPE_DIR/scripts/breakline_z.py" verify \
  --repo-root "$REPO_ROOT" --data-dir "$DATA_DIR" --sources "$RECIPE_DIR/sources.tsv" \
  --regime "$REGIME" --expect-samples "$EXP_SAMPLES" --expect-bytes "$EXP_BYTES"

echo "[$(date -Is)] verify done dataset=$DATASET_ID"
