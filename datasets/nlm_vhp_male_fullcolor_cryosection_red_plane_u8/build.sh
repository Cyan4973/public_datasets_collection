#!/usr/bin/env bash
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="nlm_vhp_male_fullcolor_cryosection_red_plane_u8"
DL="$DATA_ROOT/downloads/$DATASET_ID"
TABLE="$RECIPE_DIR/scripts/slices.tsv"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID"

[ -s "$DL/slices_sha256.tsv" ] || { echo "FATAL: missing $DL/slices_sha256.tsv; run download.sh first" >&2; exit 1; }
nfiles="$(find "$DL/fullbody" -maxdepth 1 -name 'a_vm*.raw.Z' | wc -l | tr -d ' ')"
[ "$nfiles" = "126" ] || { echo "FATAL: expected 126 slice files in $DL/fullbody, found $nfiles" >&2; exit 1; }

python3 -I "$RECIPE_DIR/scripts/vhp.py" selftest
python3 -I "$RECIPE_DIR/scripts/vhp.py" build --table "$TABLE" --dl "$DL/fullbody" \
  --sha-record "$DL/slices_sha256.tsv" --data-root "$DATA_ROOT"

echo "[$(date -Is)] build done dataset=$DATASET_ID"
