#!/usr/bin/env bash
# Documents and reproduces how sources.tsv was resolved (not part of the
# acquisition path). Fetches the small publisher index files into a temporary
# directory and prints the regenerated sources.tsv to stdout.
#   bash discover.sh > /tmp/sources.tsv && diff /tmp/sources.tsv sources.tsv
set -euo pipefail
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
BASE="https://physionet.org/files/veterinary-vitals-anesthesia/1.0.0"
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT
for f in track_inventory.csv record_manifest.csv SHA256SUMS.txt; do
  curl -fsSL --retry 5 --retry-delay 5 --max-time 120 -o "$TMP/$f" "$BASE/$f"
done
curl -fsSL --retry 5 --retry-delay 5 --max-time 120 -o "$TMP/vital_listing.html" "$BASE/vital/"
python3 -I "$RECIPE_DIR/scripts/discover.py" sources \
  --track-inventory "$TMP/track_inventory.csv" \
  --record-manifest "$TMP/record_manifest.csv" \
  --sha256sums "$TMP/SHA256SUMS.txt" \
  --listing "$TMP/vital_listing.html"
