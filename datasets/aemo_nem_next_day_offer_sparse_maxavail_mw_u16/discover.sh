#!/usr/bin/env bash
# Resolve the nested daily Next_Day_Offer_Energy_SPARSE members to range-fetch
# from the 12 monthly AEMO ARCHIVE zips (2025-11 .. 2026-10) and write
# scripts/members.tsv.
#
# Only small metadata requests: the ARCHIVE directory listing (for the outer
# zip sizes) and the last 64 KiB of each outer zip (its central directory).
# Run by the recipe author on 2026-12-23 (first with 4 days/month, re-run the
# same day with 8 days/month: the 48 original rows came out byte-identical and
# all 12 outer zip sizes unchanged); download.sh uses the frozen TSV.
# CURRENT/ dailies are deliberately not used: they roll into ARCHIVE monthly
# bundles after ~2 months, so ARCHIVE pins are the stable ones.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
UA="openzl-public-datasets-aemo-offer/1.0"
BASE="https://nemweb.com.au/Reports/ARCHIVE/Next_Day_Offer_Energy_SPARSE"
DAYS="01,04,08,11,15,18,22,25"   # 8 trading days per archive month (96 reports, ~120 MB primary)
MONTHS=(20251101 20251201 20260101 20260201 20260301 20260401 20260501 20260601
        20260701 20260801 20260901 20261001)

TMP="$(mktemp -d /tmp/aemo_offer_discover.XXXXXX)"
trap 'rm -rf "$TMP"' EXIT
curl --fail --silent --show-error --location --max-time 120 --user-agent "$UA" \
  --output "$TMP/listing.html" "$BASE/"

: > "$TMP/tails.tsv"
for m in "${MONTHS[@]}"; do
  w="PUBLIC_NEXT_DAY_OFFER_ENERGY_SPARSE_$m.zip"
  size="$(grep -o "[0-9]\+ <A HREF=\"/Reports/ARCHIVE/Next_Day_Offer_Energy_SPARSE/$w\"" "$TMP/listing.html" | awk '{print $1}')"
  [ -n "$size" ] || { echo "FATAL: $w not in ARCHIVE listing" >&2; exit 1; }
  curl --fail --silent --show-error --location --max-time 120 --user-agent "$UA" \
    --range "-65536" --output "$TMP/$w.tail" "$BASE/$w"
  printf '%s\t%s\t%s\n' "$w" "$size" "$TMP/$w.tail" >> "$TMP/tails.tsv"
done

python3 -I "$RECIPE_DIR/scripts/parse_cd.py" --days "$DAYS" \
  --out "$RECIPE_DIR/scripts/members.tsv" < "$TMP/tails.tsv"
echo "wrote $RECIPE_DIR/scripts/members.tsv"
