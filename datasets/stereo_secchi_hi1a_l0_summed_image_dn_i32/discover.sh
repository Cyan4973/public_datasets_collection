#!/usr/bin/env bash
# Re-derive sources.tsv: list the target day directories, Range-probe headers and extension
# tails, apply the regime, pin the first passing s4h1A frame per day. Not run by download.sh;
# documents how the pins were resolved (2026-12-21). Network I/O is curl (via discover.py).
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
WORK="${DISCOVER_DIR:-/tmp/autocollect/stereo_secchi_hi1a_l0_summed_image_dn_i32/discover}"
mkdir -p "$WORK"
python3 -I -B "$RECIPE_DIR/scripts/discover.py" --work "$WORK" --out "$WORK/sources.tsv"
if [ -f "$RECIPE_DIR/sources.tsv" ] && cmp -s <(grep -v '^#' "$WORK/sources.tsv") <(grep -v '^#' "$RECIPE_DIR/sources.tsv"); then
  echo "sources.tsv unchanged"
else
  echo "sources.tsv differs from the pinned copy (or none pinned yet): $WORK/sources.tsv"
fi
