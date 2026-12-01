#!/usr/bin/env bash
# Resolve files.tsv: fetch the raw-collection inventory, apply the selection
# rule in scripts/select_files.py, then fetch each selected product's PDS3
# label (MD5_CHECKSUM, ROWS, START_TIME) and HEAD (Content-Length).
# Documentation of how files.tsv was produced; not run by the pipeline.
# Usage: bash discover.sh [WORK_DIR]   (default /tmp/autocollect/<id>/discover)
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATASET_ID="nasa_pds_juno_mwr_perijove_receiver_counts_u16"
WORK="${1:-/tmp/autocollect/$DATASET_ID/discover}"
BASE="https://atmos.nmsu.edu/PDS/data/jnomwr_0100V2"
UA="openzl-public-datasets-juno-mwr/1.0"
mkdir -p "$WORK/labels" "$WORK/heads"

curl -fsS --max-time 300 --retry 3 -A "$UA" -o "$WORK/inventory.csv" \
  "$BASE/DATA/collection_data_raw_inventory.csv"
python3 "$RECIPE_DIR/scripts/select_files.py" select \
  --inventory "$WORK/inventory.csv" --out "$WORK/selected.tsv"

tail -n +2 "$WORK/selected.tsv" | while IFS=$'\t' read -r dir file _rest; do
  [ -s "$WORK/labels/$file.LBL" ] || curl -fsS --max-time 60 --retry 3 -A "$UA" \
    -o "$WORK/labels/$file.LBL" "$BASE/DATA/EDR/$dir/$file.LBL"
  [ -s "$WORK/heads/$file.head" ] || curl -fsS --max-time 60 --retry 3 -A "$UA" -I \
    -o "$WORK/heads/$file.head" "$BASE/DATA/EDR/$dir/$file.CSV"
done

python3 "$RECIPE_DIR/scripts/select_files.py" finalize \
  --selected "$WORK/selected.tsv" --labels "$WORK/labels" --heads "$WORK/heads" \
  --out "$RECIPE_DIR/files.tsv"
