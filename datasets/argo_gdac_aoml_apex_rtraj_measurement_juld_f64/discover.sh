#!/usr/bin/env bash
# Provenance only: regenerate a candidate download plan from the live GDAC index.
# Not part of the download/build path; download_plan.tsv is the pinned snapshot
# (index 'Date of update : 20261219150957'). A fresh run will differ as the GDAC
# index and files are rewritten.
set -euo pipefail

DATASET_ID="argo_gdac_aoml_apex_rtraj_measurement_juld_f64"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) BASE="$DATA_DIR" ;; *) BASE="$REPO_ROOT/$DATA_DIR" ;; esac
OUT_DIR="$BASE/discovery/$DATASET_ID"
LOG_DIR="$BASE/logs/$DATASET_ID"
mkdir -p "$OUT_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/discover.$RUN_TS.log" "$LOG_DIR/discover.latest.log") 2>&1

curl -fsS -L --http1.1 --retry 5 --retry-delay 5 -o "$OUT_DIR/ar_index_global_traj.txt" \
  https://data-argo.ifremer.fr/ar_index_global_traj.txt
sha256sum "$OUT_DIR/ar_index_global_traj.txt"
python3 -I -B "$RECIPE_DIR/scripts/discover.py" --index "$OUT_DIR/ar_index_global_traj.txt" \
  --out "$OUT_DIR/download_plan.candidate.tsv"
