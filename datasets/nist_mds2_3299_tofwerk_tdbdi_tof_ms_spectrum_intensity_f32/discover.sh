#!/usr/bin/env bash
# Regenerate scripts/members.tsv (documentation of how the pins were resolved;
# not part of download/build). Reads the last 64 KiB of the mds2-3299
# explosives zip with one range request, parses the end-of-central-directory
# and central directory, and prints one row per raw TofDaq .h5 member under
# "Raw MS Data Files (.h5 and .mzML)/" with local-header offset, data offset
# (local header has no extra field; re-checked by download.sh), sizes and CRC.
# Usage: bash discover.sh > /tmp/members.tsv
set -euo pipefail
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ZIP_URL="https://data.nist.gov/od/ds/ark:/88434/mds2-3299/TD-DBDI-MS%20Explosives%20NIST%20Data%20Publication.zip"
ZIP_SIZE=3165366716
TAIL_LEN=65536
TMP="$(mktemp -d /tmp/mds2_3299_discover.XXXXXX)"
trap 'rm -rf "$TMP"' EXIT
curl --globoff -fsSL --max-time 120 -r "$((ZIP_SIZE - TAIL_LEN))-$((ZIP_SIZE - 1))" -o "$TMP/tail.bin" "$ZIP_URL"
python3 -I -B "$RECIPE_DIR/scripts/zipcheck.py" list "$TMP/tail.bin" "$((ZIP_SIZE - TAIL_LEN))"
