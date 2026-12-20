#!/usr/bin/env bash
# Authoring only (not part of download/build): re-resolve sources.tsv and select_report.json
# from S3 listings and 16 KiB header range reads. See scripts/discover.py for the rules.
set -euo pipefail
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
WORK="${DISCOVER_WORK:-/tmp/autocollect/nasa_heliocloud_hinode_eis_l0_fexii195_window_dn_i16/discover}"
mkdir -p "$WORK"
cd "$WORK"
python3 -I "$RECIPE_DIR/scripts/discover.py" --work "$WORK" --recipe-dir "$RECIPE_DIR"
