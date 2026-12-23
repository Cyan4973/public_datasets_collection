#!/usr/bin/env bash
# Documents how sources.tsv was resolved. Not part of the acceptance path:
# download.sh uses the committed sources.tsv and never re-lists the container.
#
# Fetches the anonymous Azure blob container listing for
# Datasets/Wholesale/BidsAndOffers/Offers/ (following NextMarker paging; two
# pages on 2026-12-23) and prints one sources.tsv row per first-of-month daily
# file YYYYMM01_Offers.csv from FIRST_MONTH through LAST_MONTH.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="nz_emi_energy_offer_tranche_megawatts_kw_u32"
FIRST_MONTH="${FIRST_MONTH:-201301}"
LAST_MONTH="${LAST_MONTH:-202210}"
DISC_DIR="$DATA_ROOT/discovery/$DATASET_ID"
mkdir -p "$DISC_DIR"

BASE='https://emidatasets.blob.core.windows.net/publicdata?restype=container&comp=list&prefix=Datasets/Wholesale/BidsAndOffers/Offers/'
: > "$DISC_DIR/listing.xml"
marker=""
page=0
while :; do
  url="$BASE"
  [[ -z "$marker" ]] || url="$BASE&marker=$marker"
  curl -fsS --max-time 120 --retry 3 -o "$DISC_DIR/page$page.xml" "$url"
  cat "$DISC_DIR/page$page.xml" >> "$DISC_DIR/listing.xml"
  marker="$(grep -o '<NextMarker>[^<]*</NextMarker>' "$DISC_DIR/page$page.xml" | sed 's/<[^>]*>//g' || true)"
  page=$((page + 1))
  [[ -n "$marker" ]] || break
done

python3 -I "$RECIPE_DIR/scripts/emi_offers.py" discover \
  --listing "$DISC_DIR/listing.xml" --first-month "$FIRST_MONTH" --last-month "$LAST_MONTH" \
  > "$DISC_DIR/sources.tsv"
echo "wrote $DISC_DIR/sources.tsv ($(($(wc -l < "$DISC_DIR/sources.tsv") - 1)) files, $page listing page(s))" >&2
if cmp -s "$DISC_DIR/sources.tsv" "$RECIPE_DIR/sources.tsv"; then
  echo "listing matches committed sources.tsv" >&2
else
  echo "listing DIFFERS from committed sources.tsv (upstream revision or new files)" >&2
fi
