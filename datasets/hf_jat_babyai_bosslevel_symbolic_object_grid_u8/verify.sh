#!/usr/bin/env bash
# Verify the BabyAI BossLevel object-grid samples: re-decode the pinned local shards, re-derive
# every episode through an independent per-step slicing path, and compare bytes, index rows,
# value ranges, degeneracy checks and manifest totals.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="hf_jat_babyai_bosslevel_symbolic_object_grid_u8"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/verify.$RUN_TS.log" "$LOG_DIR/verify.latest.log") 2>&1
echo "[$(date -Is)] verify start dataset=$DATASET_ID"

python3 -I -B "$RECIPE_DIR/scripts/selftest_minipq.py"
python3 -I -B "$RECIPE_DIR/scripts/selftest_jat.py"

# pinned checksums of the local shards (no network)
python3 -I - "$RECIPE_DIR/resources.tsv" "$DATA_ROOT/downloads/$DATASET_ID" <<'PY'
import hashlib, os, sys
for line in open(sys.argv[1], encoding="utf-8"):
    if not line.strip() or line.startswith("#"):
        continue
    name, _, size, sha, _, _ = line.rstrip("\n").split("\t")
    path = os.path.join(sys.argv[2], name)
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        while block := fh.read(16 << 20):
            h.update(block)
    if os.path.getsize(path) != int(size) or h.hexdigest() != sha:
        raise SystemExit(f"{name}: local shard does not match pinned size/sha256")
print("local shard checksums ok")
PY

python3 -I -B "$RECIPE_DIR/scripts/jat_babyai.py" verify \
  --resources "$RECIPE_DIR/resources.tsv" \
  --downloads "$DATA_ROOT/downloads/$DATASET_ID" \
  --data-root "$DATA_ROOT" \
  --index "$DATA_ROOT/index/$DATASET_ID/samples.jsonl" \
  --stats "$DATA_ROOT/filtered/$DATASET_ID/ingest_stats.json" \
  --manifest "$RECIPE_DIR/manifest.toml"

echo "[$(date -Is)] verify done dataset=$DATASET_ID"
