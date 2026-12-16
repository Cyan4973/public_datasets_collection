#!/usr/bin/env bash
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="bossdb_microns_minnie65_static_segmentation_2um_u64"
DL="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/verify.$RUN_TS.log" "$LOG_DIR/verify.latest.log") 2>&1
echo "[$(date -Is)] verify start dataset=$DATASET_ID"

# Manifest totals for the single primary series.
read -r EXPECT_SAMPLES EXPECT_BYTES < <(python3 -I - "$RECIPE_DIR/manifest.toml" <<'PY'
import sys, tomllib
m = tomllib.load(open(sys.argv[1], "rb"))
s = [x for x in m["series"] if x.get("role") == "primary"]
assert len(s) == 1, "expected exactly one primary series"
print(s[0]["sample_count"], s[0]["total_size_bytes"])
PY
)

ARGS=()
if [ "$EXPECT_SAMPLES" != "0" ]; then
  ARGS+=(--expect-samples "$EXPECT_SAMPLES" --expect-bytes "$EXPECT_BYTES")
else
  echo "WARNING: manifest sample_count is 0 (not yet realized); totals not compared"
fi

python3 -I "$RECIPE_DIR/scripts/microns_seg.py" verify \
  --info "$DL/info.json" \
  --shard "$DL/0.shard" \
  --samples-dir "$DATA_ROOT/samples/$DATASET_ID" \
  --index "$DATA_ROOT/index/$DATASET_ID/samples.jsonl" \
  --stats "$DATA_ROOT/filtered/$DATASET_ID/build_stats.json" \
  --data-root "$DATA_ROOT" \
  "${ARGS[@]}"

echo "[$(date -Is)] verify done dataset=$DATASET_ID"
