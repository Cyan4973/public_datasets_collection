#!/usr/bin/env bash
# Independently re-derive every sample from the downloaded archive JSON and
# check bytes, index, manifest totals, and degeneracy rules.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="nomad_fhiaims_binaries_pbe_band_energies_f64"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/verify.$RUN_TS.log" "$LOG_DIR/verify.latest.log") 2>&1
echo "[$(date -Is)] verify start dataset=$DATASET_ID"

if [[ -f "$DATA_ROOT/downloads/$DATASET_ID/archives.sha256" ]]; then
  (cd "$DATA_ROOT/downloads/$DATASET_ID/archives" && sha256sum --check --quiet "../archives.sha256")
fi
python3 -I "$RECIPE_DIR/scripts/verify_samples.py" "$RECIPE_DIR" "$DATA_ROOT"

echo "[$(date -Is)] verify done dataset=$DATASET_ID"
