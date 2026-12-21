#!/usr/bin/env bash
# Independently re-derive every sample from the pinned CSVs (csv-module parser,
# separate code from build) and check bytes, index rows, ingest statistics,
# manifest counts, and non-degeneracy.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATASET_ID="westermo_testsys_node_mem_available_cache_bytes_u64"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in
  /*) DATA_ROOT="$DATA_DIR" ;;
  *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;;
esac
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/verify.$RUN_TS.log" "$LOG_DIR/verify.latest.log") 2>&1
echo "[$(date -Is)] verify start dataset=$DATASET_ID"

while IFS=$'\t' read -r system file size blob sha; do
  [[ "$system" == "system" || -z "$system" ]] && continue
  python3 -I -B "$RECIPE_DIR/scripts/westermo_mem.py" checkfile \
    --file "$DOWNLOAD_DIR/$file" --size "$size" --git-blob-sha1 "$blob" --sha256 "$sha" \
    || { echo "VERIFY FAILED: pin mismatch for $file" >&2; exit 1; }
done < "$RECIPE_DIR/resources.tsv"

python3 -I -B "$RECIPE_DIR/scripts/selftest.py" 2>/dev/null
python3 -I -B "$RECIPE_DIR/scripts/verify_samples.py" \
  --resources "$RECIPE_DIR/resources.tsv" \
  --downloads "$DOWNLOAD_DIR" \
  --data-root "$DATA_ROOT" \
  --manifest "$RECIPE_DIR/manifest.toml"
echo "[$(date -Is)] verify done dataset=$DATASET_ID"
