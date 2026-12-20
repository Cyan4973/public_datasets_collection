#!/usr/bin/env bash
# Documents how scripts/selection.tsv was resolved (metadata-only probes).
# Fetches Files/File_list.json, then walks the MAT v5 element chain of every
# listed .mat with 4 KiB range reads (scripts/discover.py) and prints the
# selection TSV. Never fetches bulk columns.
#
# Usage: DATA_DIR=/tmp/somewhere bash discover.sh > scripts/selection.tsv
set -euo pipefail
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
DATASET_ID="bia_sbiad3605_minflux_npc_detector_channel_ratio_f64"
WORK="$DATA_DIR/discover/$DATASET_ID"
BASE="https://ftp.ebi.ac.uk/biostudies/fire/S-BIAD/605/S-BIAD3605"
mkdir -p "$WORK"
[ -s "$WORK/File_list.json" ] || curl -fsS -L --retry 10 --retry-delay 3 --retry-all-errors --max-time 300 \
  -o "$WORK/File_list.json" "$BASE/Files/File_list.json"
python3 -I "$SCRIPT_DIR/scripts/discover.py" "$WORK/File_list.json"
