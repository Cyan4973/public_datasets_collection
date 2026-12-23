#!/usr/bin/env bash
# Re-derive sources.tsv (the pinned product list) from the DARTS listings of
# sln-l-lrs-5-sndr-ss-high-v2.0. Not part of the download/build path; it
# documents how the pinned list was resolved (run 2026-12-23). Fetches the
# root listing, day listings and up to 20 labels per visited day (each ~2.6 KB)
# plus one HEAD per chosen .img. Rule: see scripts/discover.py.
# Usage: discover.sh [WORK_DIR]   (writes WORK_DIR/sources.tsv)
set -euo pipefail
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
WORK="${1:-/tmp/autocollect/darts_selene_lrs_sndr_ss_high_radargram_echo_dn_u8/discover}"
mkdir -p "$WORK"
python3 -I -B "$RECIPE_DIR/scripts/discover.py" "$WORK" "$WORK/sources.tsv"
