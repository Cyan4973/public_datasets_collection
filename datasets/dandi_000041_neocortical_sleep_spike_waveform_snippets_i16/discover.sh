#!/usr/bin/env bash
# Documentation only (not part of download/build/verify): fetch the asset
# listing and the 22 LINDI JSON indexes (~10 MB) and print the per-session
# SpikeWaveforms table and the shank arrays the selection rule picks. This is how
# selection.tsv was resolved on 2026-12-20; see scripts/discover_lindi.py.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="dandi_000041_neocortical_sleep_spike_waveform_snippets_i16"
OUT="$DATA_ROOT/downloads/$DATASET_ID/discovery"
API="https://api.dandiarchive.org/api/dandisets/000041/versions/0.261104.0300"

mkdir -p "$OUT/lindi"
curl -fsS --max-time 300 -o "$OUT/assets_listing.json" "$API/assets/?page_size=1000&order=path"
python3 -c 'import json,sys; [print(a["asset_id"]) for a in json.load(open(sys.argv[1]))["results"]]' \
  "$OUT/assets_listing.json" | while read -r asset_id; do
  curl -fsS --max-time 300 -o "$OUT/lindi/$asset_id.json" \
    "https://lindi.neurosift.org/dandi/dandisets/000041/assets/$asset_id/nwb.lindi.json"
done
python3 "$RECIPE_DIR/scripts/discover_lindi.py" "$OUT"
