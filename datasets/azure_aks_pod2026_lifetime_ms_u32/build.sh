#!/usr/bin/env bash
# Build per-shard pod-lifetime samples (deleted_time - created_time, ms,
# uint32 LE) from the locally downloaded Azure Pod Trace 2026 archive.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="azure_aks_pod2026_lifetime_ms_u32"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
ARCHIVE="$DATA_ROOT/downloads/$DATASET_ID/AzurePodDataset2026.tar.gz"
ARCHIVE_BYTES=1756175802

mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID"

[[ -f "$ARCHIVE" ]] || { echo "FATAL: missing $ARCHIVE; run download.sh first" >&2; exit 1; }
[[ "$(stat -c %s "$ARCHIVE")" == "$ARCHIVE_BYTES" ]] || { echo "FATAL: archive size mismatch" >&2; exit 1; }

python3 -I "$RECIPE_DIR/scripts/build_lifetimes.py" \
  --archive "$ARCHIVE" \
  --data-root "$DATA_ROOT" \
  --expect-shards 672 \
  --expect-rows 85570448 \
  --expect-missing 19768534

echo "[$(date -Is)] build done dataset=$DATASET_ID"
