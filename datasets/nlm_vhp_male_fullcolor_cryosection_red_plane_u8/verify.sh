#!/usr/bin/env bash
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="nlm_vhp_male_fullcolor_cryosection_red_plane_u8"
DL="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/verify.$RUN_TS.log" "$LOG_DIR/verify.latest.log") 2>&1
echo "[$(date -Is)] verify start dataset=$DATASET_ID"

command -v gzip >/dev/null || { echo "FATAL: gzip is required for the independent .Z decode" >&2; exit 1; }

# Independent re-derivation: gzip -dc (a separate LZW implementation) instead of the
# build's pure-Python decoder; compares every sample byte-for-byte.
python3 -I "$RECIPE_DIR/scripts/verify_vhp.py" \
  --table "$RECIPE_DIR/scripts/slices.tsv" \
  --dl "$DL/fullbody" \
  --sha-record "$DL/slices_sha256.tsv" \
  --data-root "$DATA_ROOT" \
  --manifest "$RECIPE_DIR/manifest.toml"

echo "[$(date -Is)] verify done dataset=$DATASET_ID"
