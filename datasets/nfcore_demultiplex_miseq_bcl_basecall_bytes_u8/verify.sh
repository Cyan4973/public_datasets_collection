#!/usr/bin/env bash
# Independent re-derivation (hand-written gzip+tar walker, no tarfile) and
# byte-for-byte comparison of every sample; index and manifest consistency;
# constant/degenerate/duplicate rejection; no-call fraction report.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="nfcore_demultiplex_miseq_bcl_basecall_bytes_u8"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
INDEX="$DATA_ROOT/index/$DATASET_ID/samples.jsonl"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/verify.$RUN_TS.log" "$LOG_DIR/verify.latest.log") 2>&1
echo "[$(date -Is)] verify start dataset=$DATASET_ID"
[[ -s "$INDEX" ]] || { echo "FATAL: missing index $INDEX; run build.sh first" >&2; exit 1; }

python3 -I -B "$RECIPE_DIR/scripts/bcl_verify.py" \
  "$DOWNLOAD_DIR/220422_M11111_0222_000000000-K9H97.tar.gz" "$DOWNLOAD_DIR/RunInfo.xml" \
  "$INDEX" "$RECIPE_DIR/manifest.toml" "$DATA_ROOT"
echo "[$(date -Is)] verify done dataset=$DATASET_ID"
