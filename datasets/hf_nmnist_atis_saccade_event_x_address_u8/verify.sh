#!/usr/bin/env bash
# Verify: independently re-derive every X-address sample from the downloaded
# recordings, byte-compare, recheck the index, manifest counts, floors and
# degeneracy rules.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="hf_nmnist_atis_saccade_event_x_address_u8"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
export PYTHONDONTWRITEBYTECODE=1

mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/verify.$RUN_TS.log" "$LOG_DIR/verify.latest.log") 2>&1
echo "[$(date -Is)] verify start dataset=$DATASET_ID data_root=$DATA_ROOT"

python3 -I "$RECIPE_DIR/scripts/selftest.py"
# Inventory pin (also enforced by download/build).
want="$(python3 -I -c "import sys; sys.path.insert(0, '$RECIPE_DIR/scripts'); import nmnist; print(nmnist.FILES_TSV_SHA256)")"
got="$(sha256sum "$RECIPE_DIR/files.tsv" | awk '{print $1}')"
[ "$got" = "$want" ] || { echo "FATAL: files.tsv sha256 $got != $want" >&2; exit 1; }
python3 -I "$RECIPE_DIR/scripts/nmnist_verify.py" "$RECIPE_DIR" "$DATA_ROOT"

echo "[$(date -Is)] verify done dataset=$DATASET_ID"
