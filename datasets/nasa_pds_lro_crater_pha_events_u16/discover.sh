#!/usr/bin/env bash
# Documentation of how days.tsv was resolved (run 2026-11-30). Not part of the
# download/build path; download.sh uses the pinned days.tsv only.
#
#   1. fetch the volume inventory CHECKSUMS.TXT and DOCUMENT/MODE_CHANGES.TAB
#   2. scripts/select_days.py picks 48 labeled, whole-day-nominal L0 primary
#      science days evenly spaced over the archive (2009-180 .. 2026-273)
#   3. HEAD each selected file to pin its full Content-Length
#
# Usage: bash discover.sh [OUT_DIR]   (default /tmp/autocollect/nasa_pds_lro_crater_pha_events_u16/discover)
set -euo pipefail
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
OUT="${1:-/tmp/autocollect/nasa_pds_lro_crater_pha_events_u16/discover}"
BASE="https://pds-ppi.igpp.ucla.edu/data/LRO-L-CRAT-2-EDR-RAWDATA-V1.0"
N_DAYS="${N_DAYS:-48}"
mkdir -p "$OUT"
curl -fsSL --retry 5 --max-time 600 -o "$OUT/CHECKSUMS.TXT" "$BASE/CHECKSUMS.TXT"
curl -fsSL --retry 5 --max-time 120 -o "$OUT/MODE_CHANGES.TAB" "$BASE/DOCUMENT/MODE_CHANGES.TAB"
python3 -I -B "$RECIPE_DIR/scripts/select_days.py" "$OUT/CHECKSUMS.TXT" "$OUT/MODE_CHANGES.TAB" "$N_DAYS" > "$OUT/selected.tsv"
{
  printf 'day\tfilename\tfull_size_bytes\tfull_md5\turl\n'
  while IFS=$'\t' read -r day path md5; do
    url="$BASE/$path"
    size="$(curl -fsSIL --retry 3 --max-time 90 "$url" | tr -d '\r' \
            | awk -F': ' 'tolower($1)=="content-length"{v=$2} END{print v}')"
    printf '%s\t%s\t%s\t%s\t%s\n' "$day" "$(basename "$path")" "$size" "$md5" "$url"
  done < "$OUT/selected.tsv"
} > "$OUT/days.tsv"
echo "wrote $OUT/days.tsv; compare with $RECIPE_DIR/days.tsv"
