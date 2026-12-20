#!/usr/bin/env bash
# Re-derive every sample from the local shard with an independent hand-written
# tar walker and regex NPY parser, compare bytes and index fields, and reject
# degenerate, duplicate, out-of-range or miscounted output.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="commaai_commavq_driving_video_vq_tokens_i16"
SHARD_SHA256="dde70cd3bd6905047e1e4d3e7e6e4fd281eb5d79912f951523e1d217215e84d8"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/verify.$RUN_TS.log" "$LOG_DIR/verify.latest.log") 2>&1
echo "[$(date -Is)] verify start dataset=$DATASET_ID"

shard="$DATA_ROOT/downloads/$DATASET_ID/data-0000.tar.gz"
printf '%s  %s\n' "$SHARD_SHA256" "$shard" | sha256sum --check --status \
  || { echo "FATAL: shard missing or SHA-256 mismatch" >&2; exit 1; }

read -r EXPECT_COUNT EXPECT_BYTES < <(python3 -I - "$RECIPE_DIR/manifest.toml" <<'EOF'
import sys, tomllib
m = tomllib.load(open(sys.argv[1], "rb"))
s = [x for x in m["series"] if x.get("role") == "primary"]
assert len(s) == 1, "expected exactly one primary series"
print(s[0]["sample_count"], s[0]["total_size_bytes"])
EOF
)

python3 -I "$RECIPE_DIR/scripts/commavq.py" verify \
  --archive "$shard" \
  --data-root "$DATA_ROOT" \
  --index "$DATA_ROOT/index/$DATASET_ID/samples.jsonl" \
  --stats "$DATA_ROOT/filtered/$DATASET_ID/ingest_stats.json" \
  --expect-count "$EXPECT_COUNT" --expect-bytes "$EXPECT_BYTES"

echo "[$(date -Is)] verify done dataset=$DATASET_ID"
