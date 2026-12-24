#!/usr/bin/env bash
# How frames.tsv / excluded.tsv were resolved (2026-12-23).  Not run by the
# pipeline.  Fetches INDEX.TAB (MD5-pinned by INDEX.LBL) and the 1,160
# detached SRU EDR labels (~4.6 MB) into DISCOVER_DIR, then applies the scope
# and ERRATA rules in scripts/discover.py.
set -euo pipefail
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATASET_ID="pds_rings_juno_sru_dark_sky_radiation_frame_dn_i16"
WORK="${DISCOVER_DIR:-/tmp/autocollect/$DATASET_ID/discover}"
BASE_URL="https://pds-rings.seti.org/holdings/volumes/JNOSRU_xxxx/JNOSRU_0001"
mkdir -p "$WORK/labels"
curl -fsSL --retry 3 -o "$WORK/INDEX.TAB" "$BASE_URL/INDEX/INDEX.TAB"
curl -fsSL --retry 3 -o "$WORK/ERRATA.TXT" "$BASE_URL/ERRATA.TXT"
tail -n +2 "$WORK/INDEX.TAB" | cut -d, -f7 | tr -d '" ' | grep '^DATA/SRU_EDR/' |
  xargs -P 8 -I{} sh -c 'f="$1/labels/$(basename "$2")"; [ -s "$f" ] || curl -fsSL --retry 3 -o "$f" "$3/$2"' _ "$WORK" {} "$BASE_URL"
python3 -I "$RECIPE_DIR/scripts/discover.py" --index "$WORK/INDEX.TAB" --labels "$WORK/labels" \
  --out-frames "$RECIPE_DIR/frames.tsv" --out-excluded "$RECIPE_DIR/excluded.tsv"
