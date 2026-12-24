#!/usr/bin/env bash
# Documents how days.tsv was resolved. NOT called by download.sh.
# Fetches the public MIS document listing for report type 13052 (60-Day SCED
# Disclosure Reports), keeps only the regular daily zips (FriendlyName exactly
# "60_Day_SCED_Disclosure"; corrections and multi-day SUPPLEMENTAL zips are
# excluded), sorts them by PublishDate and selects N=64 evenly spaced docs:
# index round(i*(M-1)/(N-1)), i=0..N-1. Selection never looks at sizes.
# Listing used for the pinned days.tsv: 2026-12-23 (M=1004, publish dates
# 2024-03-24 .. 2026-12-23).
set -euo pipefail
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
N="${N:-64}"
tmp="$(mktemp -d)"
trap 'rm -rf "$tmp"' EXIT
curl -fsS --max-time 300 -o "$tmp/list.json" \
  'https://www.ercot.com/misapp/servlets/IceDocListJsonWS?reportTypeId=13052'
python3 -I "$RECIPE_DIR/scripts/smne.py" discover --listing "$tmp/list.json" --count "$N"
