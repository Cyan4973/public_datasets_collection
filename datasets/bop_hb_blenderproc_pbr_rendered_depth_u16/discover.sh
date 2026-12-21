#!/usr/bin/env bash
# Re-derive scripts/members.tsv for the pinned HF revision of hb_train_pbr.zip (23.7 GB, ZIP64)
# without downloading it: range-read the 64 KiB tail (EOCD64), a coarse map of the 205 MB central
# directory (one 16 KiB slice every 2 MiB), then targeted 16 KiB slices (interpolation search on
# (scene, frame) order, resync on PK\x01\x02) to find each scene's scene_camera.json and the 8
# evenly spaced depth/*.png entries per scene. Each scene_camera.json (~3 KB compressed) is also
# range-fetched to enumerate frame ids and check depth_scale. Roughly 5-10 MB is transferred.
# Network I/O is done by curl subprocesses. Usage: bash discover.sh [OUT_TSV]
set -euo pipefail
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
OUT="${1:-$RECIPE_DIR/scripts/members.tsv}"
WORK="${DISCOVER_WORK:-$(mktemp -d /tmp/bop_hb_pbr_discover.XXXXXX)}"
mkdir -p "$WORK"
python3 -I "$RECIPE_DIR/scripts/hbpbr.py" discover --work "$WORK" --out "$OUT"
echo "range cache kept in $WORK"
