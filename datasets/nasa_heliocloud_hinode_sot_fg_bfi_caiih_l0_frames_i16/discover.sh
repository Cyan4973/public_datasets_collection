#!/usr/bin/env bash
# Authoring-only: re-resolve sources.tsv and discover_report.json from the HelioCloud bucket
# (ListObjectsV2 + 14,400-byte header range reads, curl only). download.sh never runs this.
set -euo pipefail
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
python3 "$RECIPE_DIR/scripts/discover.py"
