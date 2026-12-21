#!/usr/bin/env bash
# Independent re-derivation from the downloaded CSV (separate parse path),
# byte-exact comparison with every sample, same missing-value policy,
# network-semantics checks, degeneracy checks and manifest totals.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="usgs_enhd_nhdplusv2_flowline_drainage_area_pathlength_f64"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"

mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/verify.$RUN_TS.log" "$LOG_DIR/verify.latest.log") 2>&1
echo "[$(date -Is)] verify start dataset=$DATASET_ID"

CSV="$DATA_ROOT/downloads/$DATASET_ID/enhd_nhdplusatts.csv"
[[ "$(stat -c %s "$CSV")" == "513270898" ]] || { echo "CSV size mismatch" >&2; exit 1; }
echo "184afe5acbe0bcef6ac7730893d0e80e  $CSV" | md5sum --check --status || { echo "CSV md5 mismatch" >&2; exit 1; }

python3 -I "$RECIPE_DIR/scripts/enhd_verify.py" --data-root "$DATA_ROOT" --manifest "$RECIPE_DIR/manifest.toml"

echo "[$(date -Is)] verify done dataset=$DATASET_ID"
