#!/usr/bin/env bash
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="bossdb_microns_minnie65_nucleus_segmentation_1um_u32"
DL="$DATA_ROOT/downloads/$DATASET_ID"
CHUNK_DIR="$DL/1024_1024_640"
TABLE="$RECIPE_DIR/scripts/chunks.tsv"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/verify.$RUN_TS.log" "$LOG_DIR/verify.latest.log") 2>&1
echo "[$(date -Is)] verify start dataset=$DATASET_ID"

# Re-check the pinned raw chunk payloads before re-deriving from them.
while IFS=$'\t' read -r key size md5; do
  [ "$key" = "key" ] && continue
  printf '%s  %s\n' "$md5" "$CHUNK_DIR/$key.gz" | md5sum --check --status || {
    echo "FATAL: chunk $key missing or MD5 mismatch" >&2; exit 1; }
done < "$TABLE"
echo "chunk_md5_ok"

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

python3 -I "$RECIPE_DIR/scripts/microns_nuclei.py" verify \
  --info "$DL/info.json" \
  --chunk-dir "$CHUNK_DIR" \
  --table "$TABLE" \
  --samples-dir "$DATA_ROOT/samples/$DATASET_ID" \
  --index "$DATA_ROOT/index/$DATASET_ID/samples.jsonl" \
  --stats "$DATA_ROOT/filtered/$DATASET_ID/build_stats.json" \
  --data-root "$DATA_ROOT" \
  "${ARGS[@]}"

echo "[$(date -Is)] verify done dataset=$DATASET_ID"
