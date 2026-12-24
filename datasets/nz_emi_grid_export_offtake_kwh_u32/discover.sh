#!/usr/bin/env bash
# Documents how sources.tsv was resolved. Not part of the acceptance path:
# download.sh uses the committed sources.tsv and never re-lists the container.
#
# Fetches the anonymous Azure blob container listing for
# Datasets/Wholesale/Metered_data/Grid_export/ (362 files 199610..202611 on
# 2026-12-23) and prints one sources.tsv row per monthly file on the fixed
# Jan/Apr/Jul/Oct lattice from FIRST_MONTH to LAST_MONTH.
#
# FIRST_MONTH=200901: full scans show negative (net-injection) kWh cells at
# GLN0332/NZST/GN/TPNZ (Glenbrook steel mill) in 199710, 199801, 199904,
# 200004, 200610, 200710, 200804, 200807 and 200810, which a uint32 family
# cannot hold. 199610, 199704 and 199707 are non-negative, but keeping them
# would leave an 11-year hole in the lattice, so the recipe uses the single
# contiguous non-negative era. 200901, 200907, 201001, 201007, 201101,
# 201201, 201301, 201501, 201910, 202001, 202604 and 202610 were fully scanned
# and contain no negatives; download.sh fails on any negative cell.
# LAST_MONTH=202610 is the last lattice month published at listing time.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="nz_emi_grid_export_offtake_kwh_u32"
FIRST_MONTH="${FIRST_MONTH:-200901}"
LAST_MONTH="${LAST_MONTH:-202610}"
DISC_DIR="$DATA_ROOT/discovery/$DATASET_ID"
mkdir -p "$DISC_DIR"

LIST_URL='https://emidatasets.blob.core.windows.net/publicdata?restype=container&comp=list&prefix=Datasets/Wholesale/Metered_data/Grid_export/'
curl -fsS --max-time 120 --retry 3 -o "$DISC_DIR/listing.xml" "$LIST_URL"

python3 -I "$RECIPE_DIR/scripts/emi_grid_export.py" discover \
  --listing "$DISC_DIR/listing.xml" --first-month "$FIRST_MONTH" --last-month "$LAST_MONTH" \
  > "$DISC_DIR/sources.tsv"
echo "wrote $DISC_DIR/sources.tsv ($(($(wc -l < "$DISC_DIR/sources.tsv") - 1)) files)" >&2
if cmp -s "$DISC_DIR/sources.tsv" "$RECIPE_DIR/sources.tsv"; then
  echo "listing matches committed sources.tsv" >&2
else
  echo "listing DIFFERS from committed sources.tsv (upstream revision or new months)" >&2
fi
