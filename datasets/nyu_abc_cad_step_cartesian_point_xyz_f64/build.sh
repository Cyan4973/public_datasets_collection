#!/usr/bin/env bash
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="nyu_abc_cad_step_cartesian_point_xyz_f64"
ARCHIVE="$DATA_ROOT/downloads/$DATASET_ID/abc_0032_step_v00.7z"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID"

command -v bsdtar >/dev/null || { echo "FATAL: bsdtar (libarchive) is required to read the 7z archive" >&2; exit 1; }
[ -s "$ARCHIVE" ] || { echo "FATAL: missing $ARCHIVE; run download.sh first" >&2; exit 1; }
# Cheap identity check before the long stream (download.sh checked SHA-256).
size="$(stat -L -c %s "$ARCHIVE")"
[ "$size" = "981130031" ] || { echo "FATAL: archive size $size != 981130031" >&2; exit 1; }

python3 -I "$RECIPE_DIR/scripts/abc_step_build.py" --archive "$ARCHIVE" --data-root "$DATA_ROOT"

echo "[$(date -Is)] build done dataset=$DATASET_ID"
