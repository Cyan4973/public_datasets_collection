#!/usr/bin/env bash
# Re-derive scripts/members.tsv for the pinned HF revision of ipd_val.zip (6.07 GB, ZIP64) without
# downloading it: range-read the 64 KiB tail (EOCD64 -> central directory 719,223 B at offset
# 6,070,478,547, 6,346 entries), read the whole central directory, require 88 aolp_cam1 and 88
# dolp_cam1 frames with identical per-scene frame sets, keep frame positions 0, 2, 4 of each scene's
# sorted list (0, 2 in the 4-frame scene 000004) for both series, and range-fetch the 15 small
# val/<scene>/scene_camera_cam1.json members to check that their frame ids equal the scene's cam1
# frame ids and carry a cam_K. About 0.8 MB is transferred; network I/O is done by curl subprocesses.
# Usage: bash discover.sh [OUT_TSV]
set -euo pipefail
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
OUT="${1:-$RECIPE_DIR/scripts/members.tsv}"
WORK="${DISCOVER_WORK:-$(mktemp -d /tmp/bop_ipd_polarization_discover.XXXXXX)}"
mkdir -p "$WORK"
python3 -I "$RECIPE_DIR/scripts/ipdpol.py" discover --work "$WORK" --out "$OUT"
echo "range cache kept in $WORK"
