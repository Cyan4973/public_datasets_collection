#!/usr/bin/env bash
# Author-time only: re-resolve the pinned epoch list (sources.tsv) from JSOC.
# One jsoc_info rs_list query plus, per chosen file, a paced HEAD and a 5,760-byte header range GET.
# No data download, no export. download.sh never re-pins: it only fetches what sources.tsv lists.
set -euo pipefail
export PYTHONDONTWRITEBYTECODE=1
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
OUT_DIR="${1:-/tmp/autocollect/jsoc_hmi_b720s_fulldisk_info_map_quality_word_u32}"
mkdir -p "$OUT_DIR"
python3 "$RECIPE_DIR/scripts/discover.py" --out "$OUT_DIR/sources.tsv" --json-out "$OUT_DIR/jsoc_info_discovery.json"
echo "wrote $OUT_DIR/sources.tsv; review it, copy it to $RECIPE_DIR/sources.tsv, then update the pins in download.sh and manifest.toml"
