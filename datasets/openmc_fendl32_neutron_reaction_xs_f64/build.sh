#!/usr/bin/env bash
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="openmc_fendl32_neutron_reaction_xs_f64"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
ARCHIVE="$DATA_ROOT/downloads/$DATASET_ID/fendl32.tar.xz"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID"

[ -s "$ARCHIVE" ] || { echo "FATAL: missing $ARCHIVE; run download.sh first" >&2; exit 1; }
[ "$(stat -c %s "$ARCHIVE")" = "335955104" ] || { echo "FATAL: archive size mismatch" >&2; exit 1; }

python3 -I "$RECIPE_DIR/scripts/selftest.py"
python3 -I "$RECIPE_DIR/scripts/build.py" --archive "$ARCHIVE" --data-root "$DATA_ROOT"

echo "[$(date -Is)] build done dataset=$DATASET_ID"
