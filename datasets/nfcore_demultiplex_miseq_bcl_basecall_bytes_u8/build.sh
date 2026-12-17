#!/usr/bin/env bash
# Build from local files only: self-test the parsers, then emit one uint8
# sample per sequencing cycle (bytes[4:] of C<n>.1/s_1_1101.bcl, unchanged).
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="nfcore_demultiplex_miseq_bcl_basecall_bytes_u8"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
SAMPLES_DIR="$DATA_ROOT/samples/$DATASET_ID"
INDEX_DIR="$DATA_ROOT/index/$DATASET_ID"
FILTER_DIR="$DATA_ROOT/filtered/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR" "$SAMPLES_DIR" "$INDEX_DIR" "$FILTER_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID"

TAR="$DOWNLOAD_DIR/220422_M11111_0222_000000000-K9H97.tar.gz"
RUNINFO="$DOWNLOAD_DIR/RunInfo.xml"
for f in "$TAR" "$RUNINFO" "$DOWNLOAD_DIR/LICENSE" "$DOWNLOAD_DIR/download_inventory.json"; do
  [[ -s "$f" ]] || { echo "FATAL: missing $f; run download.sh first" >&2; exit 1; }
done
[[ "$(wc -c < "$TAR" | tr -d ' ')" == "42674625" ]] || { echo "FATAL: tarball size changed" >&2; exit 1; }

SELFTEST_DIR="$(mktemp -d)"
trap 'rm -rf "$SELFTEST_DIR"' EXIT
python3 -I -B "$RECIPE_DIR/scripts/selftest.py" "$SELFTEST_DIR" > "$LOG_DIR/selftest.latest.log"
tail -1 "$LOG_DIR/selftest.latest.log"

python3 -I -B "$RECIPE_DIR/scripts/bcl_build.py" "$TAR" "$RUNINFO" "$SAMPLES_DIR" "$INDEX_DIR" "$FILTER_DIR" "$DATA_ROOT"
echo "[$(date -Is)] build done dataset=$DATASET_ID"
