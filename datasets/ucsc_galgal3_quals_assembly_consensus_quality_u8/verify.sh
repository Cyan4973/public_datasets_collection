#!/usr/bin/env bash
# Independently re-derive every sample from the local quality FASTA and check index, manifest, AGP gaps.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="ucsc_galgal3_quals_assembly_consensus_quality_u8"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"

mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/verify.$RUN_TS.log" "$LOG_DIR/verify.latest.log") 2>&1
echo "[$(date -Is)] verify start dataset=$DATASET_ID"

printf '%s  %s\n' "0ae45eff68c4179c71ff52729057442e" "$DATA_ROOT/downloads/$DATASET_ID/galGal3.quals.fa.gz" | md5sum --check --status \
  || { echo "VERIFY FAIL: galGal3.quals.fa.gz md5 mismatch" >&2; exit 1; }

python3 -I "$RECIPE_DIR/scripts/verify_quals.py" \
  --data-root "$DATA_ROOT" \
  --manifest "$RECIPE_DIR/manifest.toml"

echo "[$(date -Is)] verify done dataset=$DATASET_ID"
