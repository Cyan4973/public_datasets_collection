#!/usr/bin/env bash
# Documentation of how sources.tsv was resolved (2026-12-20). Not part of the
# download/build path. Fetches small metadata files plus a 16 KB range GET of
# each pool recording (about 1,800 x 16 KB = 29 MB) into WORK (default
# /tmp/autocollect/<id>/discover), then regenerates sources.tsv into WORK.
set -euo pipefail
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATASET_ID="physionet_bcn_sicu_intellivue_capnogram_co2_f32"
WORK="${WORK:-/tmp/autocollect/$DATASET_ID/discover}"
BASE="https://physionet.org/files/barcelona-sicu-signals/1.0.0"
mkdir -p "$WORK/heads"
for f in metadata.json SHA256SUMS.txt; do
  curl -fsSL --retry 5 -o "$WORK/$f" "$BASE/$f"
done
curl -fsSL --retry 5 -o "$WORK/vitals_index.html" "$BASE/vitals/"
python3 -I - "$WORK" > "$WORK/pool.txt" <<'EOF'
import json, sys
d = json.load(open(sys.argv[1] + "/metadata.json"))["sessions"]
for s in d:
    if s["duration_minutes"] >= 60 and s["n_waveform_tracks"] >= 3 and s["file_size_mb"] <= 40:
        print(s["filename"])
EOF
export WORK BASE
xargs -P 16 -I{} sh -c 'f={}; h="$WORK/heads/${f%.vital}.head"; [ -s "$h" ] || curl -fsSL --retry 3 -r 0-16383 -o "$h" "$BASE/vitals/$f"' < "$WORK/pool.txt"
python3 -I "$RECIPE_DIR/scripts/discover.py" "$WORK" "$WORK/sources.tsv"
if cmp -s "$WORK/sources.tsv" "$RECIPE_DIR/sources.tsv"; then
  echo "sources.tsv reproduced exactly"
else
  echo "sources.tsv differs from the pinned copy" >&2; exit 1
fi
