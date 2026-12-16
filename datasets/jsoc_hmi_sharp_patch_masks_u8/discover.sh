#!/usr/bin/env bash
# Author-time only: re-resolve the pinned quarterly record list (sources.tsv) from JSOC.
# One jsoc_info rs_list query plus a paced HEAD per segment file; no data download, no export.
# download.sh never re-pins: it only fetches what sources.tsv lists.
set -euo pipefail
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
OUT_DIR="${1:-/tmp/autocollect/jsoc_hmi_sharp_patch_masks_u8}"
mkdir -p "$OUT_DIR"
python3 "$RECIPE_DIR/scripts/discover.py" --out "$OUT_DIR/sources.tsv" --json-out "$OUT_DIR/jsoc_info_quarterly.json" \
  --head-cache "$OUT_DIR/head_cache.tsv"
echo "wrote $OUT_DIR/sources.tsv; review, then copy into $RECIPE_DIR/sources.tsv and update the pins in download.sh and manifest.toml"
