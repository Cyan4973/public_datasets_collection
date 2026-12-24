#!/usr/bin/env bash
# Independently re-derive every sample from the local ranges (gzip module +
# regex/struct path), compare bytes and index fields, reject degenerate,
# duplicate, stray or out-of-range output, and check manifest totals.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="hf_yfyeung_librilight_hubert_l9_km500_unit_ids_u16"
DL="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/verify.$RUN_TS.log" "$LOG_DIR/verify.latest.log") 2>&1
echo "[$(date -Is)] verify start dataset=$DATASET_ID"

read -r EXPECT_COUNT EXPECT_BYTES < <(python3 -I - "$RECIPE_DIR/manifest.toml" <<'PY'
import sys, tomllib
m = tomllib.load(open(sys.argv[1], "rb"))
s = [x for x in m["series"] if x.get("role") == "primary"]
assert len(s) == 1, "expected exactly one primary series"
print(s[0]["sample_count"], s[0]["total_size_bytes"])
PY
)

python3 -I "$RECIPE_DIR/scripts/verify_hubert_units.py" \
  --dl "$DL" \
  --data-root "$DATA_ROOT" \
  --ranges "$RECIPE_DIR/scripts/ranges.tsv" \
  --index "$DATA_ROOT/index/$DATASET_ID/samples.jsonl" \
  --expect-count "$EXPECT_COUNT" --expect-bytes "$EXPECT_BYTES"

echo "[$(date -Is)] verify done dataset=$DATASET_ID"
