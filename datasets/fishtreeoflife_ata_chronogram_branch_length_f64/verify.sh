#!/usr/bin/env bash
# verify step for the Fish Tree of Life ATA chronogram branch-length recipe (local files only).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="fishtreeoflife_ata_chronogram_branch_length_f64"
ARCHIVE="$DATA_ROOT/downloads/$DATASET_ID/actinopt_full.trees.xz"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/verify.$RUN_TS.log" "$LOG_DIR/verify.latest.log") 2>&1
echo "[$(date -Is)] verify start dataset=$DATASET_ID"

if [ ! -s "$ARCHIVE" ]; then
  echo "FATAL: missing $ARCHIVE; run download.sh first" >&2
  exit 1
fi
if [ -s "$ARCHIVE.sha256" ]; then
  (cd "$(dirname "$ARCHIVE")" && sha256sum --check --status actinopt_full.trees.xz.sha256) || {
    echo "FATAL: archive no longer matches the hash recorded by download.sh" >&2
    exit 1
  }
fi

python3 -I "$RECIPE_DIR/scripts/fishtree_verify.py" --archive "$ARCHIVE" --data-root "$DATA_ROOT" --manifest "$RECIPE_DIR/manifest.toml"

echo "[$(date -Is)] verify done dataset=$DATASET_ID"
