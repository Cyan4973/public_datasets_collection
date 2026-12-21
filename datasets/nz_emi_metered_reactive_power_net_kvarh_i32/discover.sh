#!/usr/bin/env bash
# Documents how sources.tsv was resolved. Not part of the acceptance path:
# download.sh uses the committed sources.tsv and never re-lists the container.
#
# Fetches the anonymous Azure blob container listing for
# Datasets/Wholesale/Metered_data/Reactive_power/ and prints one sources.tsv
# row per monthly file from FIRST_MONTH (the first all-'N' Flow_Direction
# month, 201210, located by full-file scans of 201012, 201101, 201201,
# 201204, 201207, 201208, 201209 = all 'X' and 201210, 201212 = all 'N')
# through LAST_MONTH.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
DATASET_ID="nz_emi_metered_reactive_power_net_kvarh_i32"
FIRST_MONTH="${FIRST_MONTH:-201210}"
LAST_MONTH="${LAST_MONTH:-202611}"
DISC_DIR="$REPO_ROOT/$DATA_DIR/discovery/$DATASET_ID"
mkdir -p "$DISC_DIR"

LIST_URL='https://emidatasets.blob.core.windows.net/publicdata?restype=container&comp=list&prefix=Datasets/Wholesale/Metered_data/Reactive_power/'
curl -fsS --max-time 120 --retry 3 -o "$DISC_DIR/listing.xml" "$LIST_URL"

python3 -I "$RECIPE_DIR/scripts/emi_reactive.py" discover \
  --listing "$DISC_DIR/listing.xml" --first-month "$FIRST_MONTH" --last-month "$LAST_MONTH" \
  > "$DISC_DIR/sources.tsv"
echo "wrote $DISC_DIR/sources.tsv ($(($(wc -l < "$DISC_DIR/sources.tsv") - 1)) files)" >&2
if cmp -s "$DISC_DIR/sources.tsv" "$RECIPE_DIR/sources.tsv"; then
  echo "listing matches committed sources.tsv" >&2
else
  echo "listing DIFFERS from committed sources.tsv (upstream revision or new months)" >&2
fi
