#!/usr/bin/env bash
# Re-resolves the pinned file list (file_list.tsv) by crawling the wwPDB
# nmr_chemical_shifts directory listings. Not part of the acceptance path:
# download.sh only uses the committed file_list.tsv.
set -euo pipefail
source "$(dirname "${BASH_SOURCE[0]}")/scripts/common.sh"
DISC_DIR="$DATA_ROOT/discovery/$DATASET_ID"
mkdir -p "$DISC_DIR/listings" "$LOG_DIR"
exec > >(tee "$LOG_DIR/discover.latest.log") 2>&1
echo "[$(date -Is)] discover start"
curl -fsSL --retry 5 --retry-delay 3 -A "$UA" -o "$DISC_DIR/top.html" "$BASE_URL/"
# Listings are single-line HTML tables: extract hrefs with a regex.
grep -oE 'href="[0-9a-z]{2}/"' "$DISC_DIR/top.html" | sed -E 's/href="(..)\/"/\1/' > "$DISC_DIR/dirs.txt"
echo "subdirectories=$(wc -l < "$DISC_DIR/dirs.txt")"
export BASE_URL UA DISC_DIR
xargs -P 8 -I{} sh -c 'curl -fsSL --retry 5 --retry-delay 3 -A "$UA" -o "$DISC_DIR/listings/{}.html" "$BASE_URL/{}/"' < "$DISC_DIR/dirs.txt"
python3 -I "$RECIPE_DIR/scripts/parse_listings.py" "$DISC_DIR/dirs.txt" "$DISC_DIR/listings" "$RECIPE_DIR/file_list.tsv"
echo "[$(date -Is)] discover done"
