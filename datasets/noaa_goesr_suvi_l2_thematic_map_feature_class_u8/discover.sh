#!/usr/bin/env bash
# Resolve and pin the SUVI L2 thematic maps used by this recipe (metadata only:
# S3 ListObjectsV2 day listings with continuation tokens + one 11,520-byte
# header range GET per examined candidate). Writes sources.tsv next to this
# script. Not called by download.sh; re-running it may pin different objects
# only if NCEI reprocesses or adds files. Selection rule: see
# scripts/suvi_discover.py and README.md.
set -euo pipefail
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
export PYTHONDONTWRITEBYTECODE=1
python3 -I "$RECIPE_DIR/scripts/suvi_discover.py" --out "$RECIPE_DIR/sources.tsv"
