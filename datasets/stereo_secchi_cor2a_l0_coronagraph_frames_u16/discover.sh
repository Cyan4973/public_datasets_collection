#!/usr/bin/env bash
# Re-derive sources.tsv: list the target day directories, Range-probe headers and extension
# tails, apply the regime, pin the first passing frame per day. Not run by download.sh;
# documents how the pins were resolved (2026-11-30). Network I/O is curl (via discover.py).
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
WORK="${DISCOVER_DIR:-/tmp/autocollect/stereo_secchi_cor2a_l0_coronagraph_frames_u16/discover}"
mkdir -p "$WORK"
python3 -I -B "$RECIPE_DIR/scripts/discover.py" --work "$WORK" --out "$WORK/sources.tsv"
if cmp -s <(grep -v '^#' "$WORK/sources.tsv") <(grep -v '^#' "$RECIPE_DIR/sources.tsv"); then
  echo "sources.tsv unchanged"
else
  echo "sources.tsv differs from the pinned copy: $WORK/sources.tsv"
fi
