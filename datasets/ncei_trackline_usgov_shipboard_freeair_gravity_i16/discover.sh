#!/usr/bin/env bash
# Documentation of how sources.tsv was resolved (run 2026-12-16; not part of
# the download/build path). Fetches the pinned survey table and walks the
# trackline directory listings with curl (HEAD for exact sizes).
# Usage: bash discover.sh <workdir>   (writes <workdir>/sources.tsv, unmapped.tsv)
set -euo pipefail
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
WORK="${1:?usage: discover.sh <workdir>}"
mkdir -p "$WORK"
curl -fsSL -o "$WORK/survey_tables.zip" https://www.ngdc.noaa.gov/mgg/trk/survey_tables.zip
echo "79627fd3525ddfff3d3706a7fac6131bd04451e11d489c69a6aba9b3b20e2c78  $WORK/survey_tables.zip" | sha256sum -c -
(cd "$WORK" && unzip -o -q survey_tables.zip trk_survey.h77ts)
python3 -I "$RECIPE_DIR/scripts/discover.py" "$WORK/trk_survey.h77ts" "$WORK/sources.tsv" "$WORK/unmapped.tsv"
