#!/usr/bin/env bash
# Metadata-only: regenerate the source plan from the live bucket listing plus
# 64 KB header range probes of each 2023 Hetch Hetchy GEC. Not called by
# download.sh. Writes to $1 (default /tmp/umbra_gec_discover/sources.discovered.tsv)
# so the pinned sources.tsv is only replaced deliberately.
set -euo pipefail
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
WORK="${DISCOVER_WORK:-/tmp/umbra_gec_discover}"
OUT="${1:-$WORK/sources.discovered.tsv}"
mkdir -p "$WORK"
python3 -I "$RECIPE_DIR/scripts/discover.py" --work "$WORK" --out "$OUT"
echo "wrote $OUT"
