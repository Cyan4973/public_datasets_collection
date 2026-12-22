#!/usr/bin/env bash
# Build uint32 samples for nasa_pds_msl_sam_qms_spyr_raw_pulse_counts_u32 from
# the local downloads only: one little-endian uint32 sample per SAM
# solid-sample pyrolysis experiment (the PULSE COUNTER column of the
# rawqmsx Level-0 table, every record in file order). See manifest.toml and
# scripts/build_qms.py.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
[[ "$DATA_DIR" = /* ]] || DATA_DIR="$REPO_ROOT/$DATA_DIR"
CANDIDATE_ID="nasa_pds_msl_sam_qms_spyr_raw_pulse_counts_u32"
LOG_DIR="$DATA_DIR/logs/$CANDIDATE_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start candidate=$CANDIDATE_ID"

[[ -f "$DATA_DIR/downloads/$CANDIDATE_ID/download_inventory.json" ]] || { echo "run download.sh first" >&2; exit 1; }
python3 -I -B "$RECIPE_DIR/scripts/build_qms.py" "$RECIPE_DIR/sources.tsv" "$DATA_DIR"

echo "[$(date -Is)] build done candidate=$CANDIDATE_ID"
