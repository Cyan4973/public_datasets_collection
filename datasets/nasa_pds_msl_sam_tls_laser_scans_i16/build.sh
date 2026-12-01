#!/usr/bin/env bash
# Build int16 samples for nasa_pds_msl_sam_tls_laser_scans_i16 from the local
# downloads only: one little-endian int16 sample of 1024 values per TLS scan
# product per emitted ADC channel (see manifest.toml and scripts/build_tls.py).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
[[ "$DATA_DIR" = /* ]] || DATA_DIR="$REPO_ROOT/$DATA_DIR"
CANDIDATE_ID="nasa_pds_msl_sam_tls_laser_scans_i16"
LOG_DIR="$DATA_DIR/logs/$CANDIDATE_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start candidate=$CANDIDATE_ID"

[[ -f "$DATA_DIR/downloads/$CANDIDATE_ID/download_inventory.json" ]] || { echo "run download.sh first" >&2; exit 1; }
python3 -I -B "$RECIPE_DIR/scripts/build_tls.py" "$RECIPE_DIR/sources.tsv" "$DATA_DIR"

echo "[$(date -Is)] build done candidate=$CANDIDATE_ID"
