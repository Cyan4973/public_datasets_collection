#!/usr/bin/env bash
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="bossdb_kuan2020_xnh_drosophila_brain_120nm_slices_u8"
DL="$DATA_ROOT/downloads/$DATASET_ID"
CHUNK_DIR="$DL/120.0_120.0_120.0"
TABLE="$RECIPE_DIR/scripts/chunks.tsv"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/verify.$RUN_TS.log" "$LOG_DIR/verify.latest.log") 2>&1
echo "[$(date -Is)] verify start dataset=$DATASET_ID"

printf '%s  %s\n' "07ef2442dcc6e84c04b655df60468ea4f65387f82e4a49c594ca5e78a6ee846c" "$DL/info.json" | sha256sum --check --status || {
  echo "FATAL: info.json missing or SHA-256 mismatch" >&2; exit 1; }

# Re-check the pinned stored chunk payloads before re-deriving from them.
while IFS=$'\t' read -r key size md5; do
  [ "$key" = "key" ] && continue
  if [ -e "$CHUNK_DIR/$key.gz" ]; then
    printf '%s  %s\n' "$md5" "$CHUNK_DIR/$key.gz" | md5sum --check --status || {
      echo "FATAL: chunk $key MD5 mismatch" >&2; exit 1; }
  else
    [ "$(wc -c < "$CHUNK_DIR/$key.raw" 2>/dev/null | tr -d ' ')" = "4194304" ] || {
      echo "FATAL: chunk $key missing" >&2; exit 1; }
  fi
done < "$TABLE"
echo "chunk_md5_ok (decoded .raw fallbacks are checked by size here and by SHA-256 below)"

read -r EXPECT_SAMPLES EXPECT_BYTES < <(python3 -I - "$RECIPE_DIR/manifest.toml" <<'PY'
import sys, tomllib
m = tomllib.load(open(sys.argv[1], "rb"))
s = [x for x in m["series"] if x.get("role") == "primary"]
assert len(s) == 1, "expected exactly one primary series"
print(s[0]["sample_count"], s[0]["total_size_bytes"])
PY
)

python3 -I "$RECIPE_DIR/scripts/xnh_slices.py" verify \
  --table "$TABLE" \
  --chunk-dir "$CHUNK_DIR" \
  --index "$DATA_ROOT/index/$DATASET_ID/samples.jsonl" \
  --data-root "$DATA_ROOT" \
  --sha-table "$DL/chunk_decoded_sha256.tsv" \
  --expect-samples "$EXPECT_SAMPLES" --expect-bytes "$EXPECT_BYTES"

echo "[$(date -Is)] verify done dataset=$DATASET_ID"
