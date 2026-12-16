#!/usr/bin/env bash
# Documentation of how the pins were resolved (2026-12-16); not part of the
# download/build/verify path. Metadata only: one HEAD per zip (size and
# Backblaze x-bz-content-sha1), then scripts/probe_layout.py reads each zip's
# central directory (64 KB tail range GET) and the GeoTIFF IFD/tile tables
# (small range GETs), runs the pinned layout check and decodes the largest
# tile with the recipe decoder. ar and gr are listed for the record only.
set -euo pipefail
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
BASE_URL="https://data.hydrosheds.org/file/hydrosheds-v1-dir"
for r in af as au eu na sa ar gr; do
  hdr="$(curl -sIL --max-time 30 "$BASE_URL/hyd_${r}_dir_30s.zip")"
  size="$(printf '%s\n' "$hdr" | awk 'tolower($1)=="content-length:"{v=$2} END{print v}' | tr -d '\r')"
  sha1="$(printf '%s\n' "$hdr" | awk 'tolower($1)=="x-bz-content-sha1:"{v=$2} END{print v}' | tr -d '\r')"
  printf '%s\t%s\t%s\n' "$r" "$size" "$sha1"
done
python3 -I "$RECIPE_DIR/scripts/probe_layout.py" af as au eu na sa
