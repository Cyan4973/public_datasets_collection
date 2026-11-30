#!/usr/bin/env bash
# Metadata-only: regenerate the source plan from the Capella Open Data STAC
# CPHD collection plus one 32 KiB head range (KVL header + XML) per candidate
# .cphd. Never touches PVP or signal blocks. Not called by download.sh.
# Scratch goes to ${DISCOVER_WORK:-/tmp/capella_cphd_pvp_discover}; the plan is
# written to $1 (default: sources.discovered.tsv in that scratch dir) so the
# pinned sources.tsv is only replaced deliberately.
set -euo pipefail
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
WORK="${DISCOVER_WORK:-/tmp/capella_cphd_pvp_discover}"
OUT="${1:-$WORK/sources.discovered.tsv}"
mkdir -p "$WORK"
python3 -I "$RECIPE_DIR/scripts/discover.py" --work "$WORK" --out "$OUT"
echo "wrote $OUT"
