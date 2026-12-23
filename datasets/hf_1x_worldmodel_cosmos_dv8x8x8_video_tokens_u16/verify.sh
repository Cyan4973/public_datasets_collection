#!/usr/bin/env bash
# Re-derive every sample from the local shards with an independent struct-based
# decoder, compare bytes and index fields, and reject out-of-range (>= 64000 or
# < 0), constant, duplicate, stray or miscounted output.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="hf_1x_worldmodel_cosmos_dv8x8x8_video_tokens_u16"
DL="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/verify.$RUN_TS.log" "$LOG_DIR/verify.latest.log") 2>&1
echo "[$(date -Is)] verify start dataset=$DATASET_ID"

SHARD_SHAS=(
  "0 c8be763868398ec848abc115e1dd3860ff83266390b4f622e13e7e719d6066e2"
  "33 218ff6972d217bf58e4caa3269606771ca122663d0c9e5f52d6f90996a33c657"
  "66 f2becdbceab8d5e6496e7896a89143bf974e33bbdeb77fca25199bf9742280d6"
  "99 c8a0dd6bc0d8b9f332c5bb26d3031cc4a2ff50cfd48fb8de29845197745d8f8a"
)
for spec in "${SHARD_SHAS[@]}"; do
  read -r k sha <<<"$spec"
  printf '%s  %s\n' "$sha" "$DL/video_$k.bin" | sha256sum --check --status \
    || { echo "FATAL: video_$k.bin missing or SHA-256 mismatch" >&2; exit 1; }
done

read -r EXPECT_COUNT EXPECT_BYTES < <(python3 -I - "$RECIPE_DIR/manifest.toml" <<'EOF'
import sys, tomllib
m = tomllib.load(open(sys.argv[1], "rb"))
s = [x for x in m["series"] if x.get("role") == "primary"]
assert len(s) == 1, "expected exactly one primary series"
print(s[0]["sample_count"], s[0]["total_size_bytes"])
EOF
)

python3 -I "$RECIPE_DIR/scripts/verify_cosmos_tokens.py" \
  --dl "$DL" \
  --data-root "$DATA_ROOT" \
  --index "$DATA_ROOT/index/$DATASET_ID/samples.jsonl" \
  --stats "$DATA_ROOT/filtered/$DATASET_ID/ingest_stats.json" \
  --expect-count "$EXPECT_COUNT" --expect-bytes "$EXPECT_BYTES"

echo "[$(date -Is)] verify done dataset=$DATASET_ID"
