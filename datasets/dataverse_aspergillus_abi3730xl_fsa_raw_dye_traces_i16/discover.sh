#!/usr/bin/env bash
# Documents how sources.tsv was resolved (run once on 2026-12-20; not part of
# the download/build path). Fetches the pinned version-1.0 dataset JSON of
# Harvard Dataverse doi:10.7910/DVN/CXX0TG and regenerates sources.tsv
# (all 4,416 .fsa files with datafile id, size and MD5).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="dataverse_aspergillus_abi3730xl_fsa_raw_dye_traces_i16"
WORK="$DATA_ROOT/discovery/$DATASET_ID"
VERSION_URL="https://dataverse.harvard.edu/api/datasets/:persistentId/versions/1.0?persistentId=doi:10.7910/DVN/CXX0TG"

mkdir -p "$WORK"
curl -fsSL --max-time 300 -o "$WORK/dataset_version_1.0.json" "$VERSION_URL"
python3 -I "$RECIPE_DIR/scripts/discover.py" "$WORK/dataset_version_1.0.json" "$RECIPE_DIR/sources.tsv"
