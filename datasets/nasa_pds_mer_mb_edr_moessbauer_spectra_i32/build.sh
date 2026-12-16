#!/usr/bin/env bash
# Build int32 little-endian Moessbauer spectrum samples from the local EDR
# products (no network). One sample per EDR readout and series:
#   mb_backscatter_counts_i32  [n_spectra, 511] backscatter counters 1-4
#   mb_reference_counts_i32    [n_spectra, 511] reference counter 5
#   mb_spectrum_lifetime_i32   auxiliary channel-0 lifetimes of those spectra
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
[[ "$DATA_DIR" = /* ]] || DATA_DIR="$REPO_ROOT/$DATA_DIR"
CANDIDATE_ID="nasa_pds_mer_mb_edr_moessbauer_spectra_i32"
LOG_DIR="$DATA_DIR/logs/$CANDIDATE_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start candidate=$CANDIDATE_ID"

[[ -f "$DATA_DIR/downloads/$CANDIDATE_ID/download_inventory.json" ]] || {
  echo "FATAL: download_inventory.json missing; run download.sh first" >&2; exit 1; }

python3 -I "$RECIPE_DIR/scripts/mb.py" build "$RECIPE_DIR/sources.tsv" "$DATA_DIR"

echo "[$(date -Is)] build done candidate=$CANDIDATE_ID"
