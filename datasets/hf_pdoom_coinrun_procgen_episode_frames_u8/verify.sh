#!/usr/bin/env bash
# Independently re-derive every sample by navigating postscript -> footer ->
# chunk offsets (build walks chunks sequentially), compare bytes, index fields,
# metadata.json record counts / mean lengths and the manifest totals.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="hf_pdoom_coinrun_procgen_episode_frames_u8"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/verify.$RUN_TS.log" "$LOG_DIR/verify.latest.log") 2>&1
echo "[$(date -Is)] verify start dataset=$DATASET_ID"

command -v zstd >/dev/null || { echo "FATAL: zstd CLI is required" >&2; exit 1; }
read -r EXPECT_SAMPLES EXPECT_BYTES < <(python3 -I - "$RECIPE_DIR/manifest.toml" <<'PY'
import sys, tomllib
m = tomllib.load(open(sys.argv[1], "rb"))
prim = [s for s in m["series"] if s.get("role") == "primary"]
print(sum(s["sample_count"] for s in prim), sum(s["total_size_bytes"] for s in prim))
PY
)

python3 -I "$RECIPE_DIR/scripts/coinrun_ar.py" verify \
  --downloads "$DATA_ROOT/downloads/$DATASET_ID" \
  --data-root "$DATA_ROOT" \
  --index "$DATA_ROOT/index/$DATASET_ID/samples.jsonl" \
  --stats "$DATA_ROOT/filtered/$DATASET_ID/build_stats.json" \
  --expect-samples "$EXPECT_SAMPLES" --expect-bytes "$EXPECT_BYTES"

echo "[$(date -Is)] verify done dataset=$DATASET_ID"
