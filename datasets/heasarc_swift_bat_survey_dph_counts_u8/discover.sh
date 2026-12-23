#!/usr/bin/env bash
# Re-resolve the pinned selection (sources.tsv, discovery_outcomes.tsv) from
# the live HEASARC Swift archive.  Not part of download/build: download.sh
# only fetches what sources.tsv pins.  Network I/O is curl only (directory
# listings and 64 KiB-1 MiB gzip-prefix range requests for the headers).
set -euo pipefail
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="heasarc_swift_bat_survey_dph_counts_u8"
WORK="$DATA_ROOT/discovery/$DATASET_ID"
mkdir -p "$WORK"
export PYTHONDONTWRITEBYTECODE=1
python3 -I -B "$RECIPE_DIR/scripts/discover.py" --recipe "$RECIPE_DIR" --work "$WORK" \
  --months 30 --window 40 2>&1 | tee "$RECIPE_DIR/discover.log"
