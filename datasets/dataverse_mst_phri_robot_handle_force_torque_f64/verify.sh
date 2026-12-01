#!/usr/bin/env bash
# Independently re-parse every pinned workbook and check every sample, the
# index, the drop policy and the manifest totals.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="dataverse_mst_phri_robot_handle_force_torque_f64"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
SOURCES="$RECIPE_DIR/sources.tsv"

mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/verify.$RUN_TS.log" "$LOG_DIR/verify.latest.log") 2>&1
echo "[$(date -Is)] verify start dataset=$DATASET_ID"

DL="$DATA_ROOT/downloads/$DATASET_ID"
count=0
while IFS=$'\t' read -r -u 3 subject block case file_id name size md5; do
  f="$DL/$subject/$name"
  [ "$(stat -c %s "$f")" = "$size" ] || { echo "VERIFY FAIL: size mismatch $f" >&2; exit 1; }
  [ "$(md5sum "$f" | cut -d' ' -f1)" = "$md5" ] || { echo "VERIFY FAIL: MD5 mismatch $f" >&2; exit 1; }
  count=$((count + 1))
done 3< <(tail -n +2 "$SOURCES")
[ "$count" = "239" ] || { echo "VERIFY FAIL: expected 239 pinned workbooks, found $count" >&2; exit 1; }

python3 -I "$RECIPE_DIR/scripts/verify_phri.py" "$DATA_ROOT" "$SOURCES" "$RECIPE_DIR/manifest.toml"

echo "[$(date -Is)] verify done dataset=$DATASET_ID"
