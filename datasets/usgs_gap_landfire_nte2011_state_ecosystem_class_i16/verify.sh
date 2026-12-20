#!/usr/bin/env bash
# Independently re-check every state raster: geometry against the TIFF header,
# stored-int16 statistics against the index, the class histogram against the
# producer's raster attribute table (.vat.dbf VALUE/COUNT), a full re-decode
# digest comparison, nodata fill <= 80 %, legend range, and manifest totals.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="usgs_gap_landfire_nte2011_state_ecosystem_class_i16"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/verify.$RUN_TS.log" "$LOG_DIR/verify.latest.log") 2>&1
echo "[$(date -Is)] verify start dataset=$DATASET_ID"

read -r EXPECT_SAMPLES EXPECT_BYTES < <(python3 -I - "$RECIPE_DIR/manifest.toml" <<'PY'
import sys, tomllib
m = tomllib.load(open(sys.argv[1], "rb"))
prim = [s for s in m["series"] if s.get("role") == "primary"]
assert len(prim) == 1, "expected exactly one primary series"
print(prim[0]["sample_count"], prim[0]["total_size_bytes"])
PY
)

python3 -I "$RECIPE_DIR/scripts/gaplf_tiff.py" verify \
  --states "$RECIPE_DIR/states.tsv" \
  --downloads "$DATA_ROOT/downloads/$DATASET_ID" \
  --samples-dir "$DATA_ROOT/samples/$DATASET_ID" \
  --index "$DATA_ROOT/index/$DATASET_ID/samples.jsonl" \
  --data-root "$DATA_ROOT" \
  --redecode "${GAPLF_VERIFY_REDECODE:-1}" \
  --require-vat 1 \
  --expect-samples "$EXPECT_SAMPLES" \
  --expect-bytes "$EXPECT_BYTES"

echo "[$(date -Is)] verify done dataset=$DATASET_ID"
