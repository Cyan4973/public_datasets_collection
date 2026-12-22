#!/usr/bin/env bash
# Re-derive scripts/members.tsv for the pinned HF revision of ipd_val.zip (6.07 GB, ZIP64) without
# downloading it: range-read the 64 KiB tail (EOCD64 -> central directory 719,223 B at offset
# 6,070,478,547, 6,346 entries), read the whole central directory, select every
# val/<scene>/depth_photoneo/<frame>.png and val/<scene>/scene_camera_photoneo.json, and range-fetch
# the 15 small camera json members to check depth_scale 0.1 and that camera frame ids equal depth
# frame ids (a scene failing this would be excluded, not rescaled; none did on 2026-12-22).
# About 0.8 MB is transferred; network I/O is done by curl subprocesses. Usage: bash discover.sh [OUT_TSV]
set -euo pipefail
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
OUT="${1:-$RECIPE_DIR/scripts/members.tsv}"
WORK="${DISCOVER_WORK:-$(mktemp -d /tmp/bop_ipd_photoneo_discover.XXXXXX)}"
mkdir -p "$WORK"
python3 -I "$RECIPE_DIR/scripts/ipdpho.py" discover --work "$WORK" --out "$OUT"
echo "range cache kept in $WORK"
