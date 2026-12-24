#!/usr/bin/env bash
# Documents how sources.tsv was resolved. Not part of the acceptance path:
# download.sh uses the committed sources.tsv and never re-lists the container.
#
# Fetches the anonymous Azure blob container listing for
# Datasets/Wholesale/Metered_data/Unit_level_generation_IR/ (323 blobs
# 200001..202611 on 2026-12-23) and prints one sources.tsv row per monthly file
# from FIRST_MONTH through LAST_MONTH (default 200001..202609; 202610 and
# 202611 use a re-coded station-level fleet and are excluded; 201609 and 201711
# are skipped by EXCLUDED_MONTHS for non-integral kWh cells, see README).
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="nz_emi_unit_level_generation_kwh_u32"
FIRST_MONTH="${FIRST_MONTH:-200001}"
LAST_MONTH="${LAST_MONTH:-202609}"
DISC_DIR="$DATA_ROOT/discovery/$DATASET_ID"
mkdir -p "$DISC_DIR"

LIST_URL='https://emidatasets.blob.core.windows.net/publicdata?restype=container&comp=list&prefix=Datasets/Wholesale/Metered_data/Unit_level_generation_IR/'
curl -fsS --max-time 120 --retry 3 -o "$DISC_DIR/listing.xml" "$LIST_URL"

python3 -I "$RECIPE_DIR/scripts/emi_unitgen.py" discover \
  --listing "$DISC_DIR/listing.xml" --first-month "$FIRST_MONTH" --last-month "$LAST_MONTH" \
  > "$DISC_DIR/sources.tsv"
echo "wrote $DISC_DIR/sources.tsv ($(($(wc -l < "$DISC_DIR/sources.tsv") - 1)) files)" >&2
if cmp -s "$DISC_DIR/sources.tsv" "$RECIPE_DIR/sources.tsv"; then
  echo "listing matches committed sources.tsv" >&2
else
  echo "listing DIFFERS from committed sources.tsv (upstream revision or new months)" >&2
fi
