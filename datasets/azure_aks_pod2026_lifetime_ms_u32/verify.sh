#!/usr/bin/env bash
# Independently re-derive every pod-lifetime sample from the archive (zlib +
# hand-written tar parser + byte splitting, no tarfile/csv) and check bytes,
# index, missing-value accounting and manifest totals.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="azure_aks_pod2026_lifetime_ms_u32"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
ARCHIVE="$DATA_ROOT/downloads/$DATASET_ID/AzurePodDataset2026.tar.gz"
ARCHIVE_BYTES=1756175802
ARCHIVE_SHA256="950386a6017c8ae855fa6010e13d6fc7e5edf2fde9555e1724f7aeddb4acfe8d"

mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/verify.$RUN_TS.log" "$LOG_DIR/verify.latest.log") 2>&1
echo "[$(date -Is)] verify start dataset=$DATASET_ID"

[[ "$(stat -c %s "$ARCHIVE")" == "$ARCHIVE_BYTES" ]] || { echo "FATAL: archive size mismatch" >&2; exit 1; }
printf '%s  %s\n' "$ARCHIVE_SHA256" "$ARCHIVE" | sha256sum --check --status \
  || { echo "FATAL: archive sha256 mismatch" >&2; exit 1; }
echo "archive_checksum=ok"

python3 -I "$RECIPE_DIR/scripts/verify_lifetimes.py" \
  --archive "$ARCHIVE" \
  --data-root "$DATA_ROOT" \
  --manifest "$RECIPE_DIR/manifest.toml" \
  --expect-shards 672 \
  --expect-rows 85570448 \
  --expect-missing 19768534

echo "[$(date -Is)] verify done dataset=$DATASET_ID"
