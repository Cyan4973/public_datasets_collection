#!/usr/bin/env bash
# Build one uint8 consensus-quality sample per galGal3 placed autosome from local downloads only.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="ucsc_galgal3_quals_assembly_consensus_quality_u8"
SERIES_ID="galgal3_consensus_quality_u8"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
SAMPLES_ROOT="$DATA_ROOT/samples/$DATASET_ID"
INDEX="$DATA_ROOT/index/$DATASET_ID/samples.jsonl"
STATS="$DATA_ROOT/filtered/$DATASET_ID/build_stats.json"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"

mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID"

for f in galGal3.quals.fa.gz chromInfo.txt.gz chromAgp.tar.gz; do
  [ -s "$DOWNLOAD_DIR/$f" ] || { echo "FATAL: missing $DOWNLOAD_DIR/$f; run download.sh first" >&2; exit 1; }
done
printf '%s  %s\n' "0ae45eff68c4179c71ff52729057442e" "$DOWNLOAD_DIR/galGal3.quals.fa.gz" | md5sum --check --status \
  || { echo "FATAL: galGal3.quals.fa.gz md5 mismatch" >&2; exit 1; }
printf '%s  %s\n' "95d7b82d1c168d47ba7c9915dd2f22611ca3d41c4e4e4c3f9f2eaff8279dd4b1" "$DOWNLOAD_DIR/chromInfo.txt.gz" | sha256sum --check --status \
  || { echo "FATAL: chromInfo.txt.gz sha256 mismatch" >&2; exit 1; }
printf '%s  %s\n' "57f1a67952b677183a5cd15c9f0e63ca908c4c3f536cd716378467fce3570f64" "$DOWNLOAD_DIR/chromAgp.tar.gz" | sha256sum --check --status \
  || { echo "FATAL: chromAgp.tar.gz sha256 mismatch" >&2; exit 1; }

rm -rf "$SAMPLES_ROOT" "$(dirname "$INDEX")"
mkdir -p "$SAMPLES_ROOT/$SERIES_ID" "$(dirname "$INDEX")" "$(dirname "$STATS")"

python3 -I "$RECIPE_DIR/scripts/galgal3_quals.py" build \
  --quals "$DOWNLOAD_DIR/galGal3.quals.fa.gz" \
  --chrominfo "$DOWNLOAD_DIR/chromInfo.txt.gz" \
  --agp "$DOWNLOAD_DIR/chromAgp.tar.gz" \
  --samples-dir "$SAMPLES_ROOT/$SERIES_ID" \
  --index "$INDEX" \
  --stats "$STATS" \
  --data-root "$DATA_ROOT"

echo "[$(date -Is)] build done dataset=$DATASET_ID"
