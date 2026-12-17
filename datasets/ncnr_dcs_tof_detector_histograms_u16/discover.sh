#!/usr/bin/env bash
# Discovery (author-time, metadata only): recursively crawl the NCNR JSON-LD
# directory listings under pub/ncnrdata/dcs/ (331 small listing GETs on
# 2026-12-16) and pin the candidate pool of DCS run files (path, size,
# server-reported SHA-256, cycle, try_rank) in sources.tsv.
# download.sh does NOT run this; it only consumes the committed sources.tsv.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="ncnr_dcs_tof_detector_histograms_u16"
DISC_DIR="$DATA_ROOT/discovery/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"

mkdir -p "$DISC_DIR/listings" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/discover.$RUN_TS.log" "$LOG_DIR/discover.latest.log") 2>&1
echo "[$(date -Is)] discover start dataset=$DATASET_ID"

python3 -I "$RECIPE_DIR/scripts/crawl_listings.py" "$DISC_DIR/listings"
python3 -I "$RECIPE_DIR/scripts/select_sources.py" "$DISC_DIR/listings/files.tsv" "$RECIPE_DIR/sources.tsv"

echo "[$(date -Is)] discover done dataset=$DATASET_ID"
