#!/usr/bin/env bash
# Authoring only (not part of download/build): re-resolve the Br frame list into sources.tsv.
# Lists each target day's B prefix anonymously and range-reads 20,160-byte headers.
set -euo pipefail
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
python3 "$RECIPE_DIR/scripts/discover.py" --out "${1:-$RECIPE_DIR/sources.tsv}"
