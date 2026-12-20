#!/usr/bin/env bash
# Authoring-only: resolve sources.tsv (120 GOLD L1A Channel-A dayside disk-scan
# minutes, 2021-03..2026-05) from S3 ListObjectsV2 pages of the anonymous NASA
# HelioCloud bucket. download.sh does not need it. See scripts/discover.py for
# the pinned selection rule.
set -euo pipefail
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
python3 "$RECIPE_DIR/scripts/discover.py" --out "$RECIPE_DIR/sources.tsv"
sha256sum "$RECIPE_DIR/sources.tsv"
