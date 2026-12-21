#!/usr/bin/env bash
# Regenerate sources.tsv (documentation of how the selection was resolved on
# 2026-12-21; download.sh does NOT run this). Fetches the IIS listing of
# mrors_0xxx/odf/ (~1 MB) and the volume MD5 manifest (~6.3 MB) into a
# temporary directory and writes the pinned selection to stdout.
set -euo pipefail
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
VOL="https://pds-geosciences.wustl.edu/mro/mro-m-rss-1-magr-v1"
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT
curl -fsSL --retry 5 --max-time 600 -o "$TMP/odf_listing.html" "$VOL/mrors_0xxx/odf/"
curl -fsSL --retry 5 --max-time 600 -o "$TMP/mrors_0xxx_261202.md5" "$VOL/mrors_0xxx_261202.md5"
python3 -I "$RECIPE_DIR/scripts/discover.py" "$TMP/odf_listing.html" "$TMP/mrors_0xxx_261202.md5"
