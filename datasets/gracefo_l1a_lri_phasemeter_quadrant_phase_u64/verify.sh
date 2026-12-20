#!/usr/bin/env bash
# Independently re-derive every sample from its source tarball (random-access
# tar read, md5 check, regex row parse driven by prod_flag, struct packing) and
# byte-compare; re-check the GRACE C reference role (housekeeping regex scan and
# Doppler spread of the stored phase), index fields, stored-dtype min/max,
# nonconstancy, distinct hashes, time order and gaps, acceptance floors and
# manifest counts.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="gracefo_l1a_lri_phasemeter_quadrant_phase_u64"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"

mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/verify.$RUN_TS.log" "$LOG_DIR/verify.latest.log") 2>&1
echo "[$(date -Is)] verify start dataset=$DATASET_ID"

PYTHONDONTWRITEBYTECODE=1 python3 -I "$RECIPE_DIR/scripts/lri.py" verify \
  --repo-root "$REPO_ROOT" --data-dir "$DATA_DIR" --sources "$RECIPE_DIR/sources.tsv" \
  --manifest "$RECIPE_DIR/manifest.toml"

echo "[$(date -Is)] verify done dataset=$DATASET_ID"
