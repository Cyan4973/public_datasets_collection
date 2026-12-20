#!/usr/bin/env bash
# Author-time plan resolution (already run 2026-12-20; its output is the
# committed sources.tsv). Re-running it makes only small requests (listing,
# 271 HEADs, 46 x 24 KB header ranges, 46 x 6 block ranges ~ 12 MB) into a
# scratch directory, and writes a candidate plan to compare with sources.tsv.
# download.sh never runs this; it uses the pinned plan.
set -euo pipefail
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
WORK="${DISCOVER_WORK:-/tmp/autocollect/jrc_glofas_flood_hazard_rp100_water_depth_f32/discover}"
mkdir -p "$WORK"
python3 -I "$RECIPE_DIR/scripts/discover.py" --work "$WORK" --out "$WORK/sources.tsv"
diff <(cut -f1-12 "$RECIPE_DIR/sources.tsv") <(cut -f1-12 "$WORK/sources.tsv") && echo "plan reproduced"
