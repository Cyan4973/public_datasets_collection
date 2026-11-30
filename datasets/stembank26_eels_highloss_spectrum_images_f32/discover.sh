#!/usr/bin/env bash
# Discovery (metadata only, not part of the acquisition path): regenerate
# scripts/pins.tsv from the bucket inventory CSV and the bucket tree API.
#   1. fetch _archive_inventory/metric_csvs/eels_dispersion_ev_per_channel.csv
#   2. range-GET the last 64 KB of every metadata-qualified candidate and record
#      whether HQ dark correction was applied (scripts/tail_probe.tsv)
#   3. apply the selection rule (scripts/stembank.py select)
#   4. list each selected file's folder with the tree API (cursor pagination
#      via the Link header) and pin bucket path, size and xetHash
# Run from anywhere; scratch goes to $DISCOVER_DIR (default /tmp/stembank26_discover).
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PY="$RECIPE_DIR/scripts/stembank.py"
WORK="${DISCOVER_DIR:-/tmp/stembank26_discover}"
UA="openzl-public-datasets-acquisition/1.0"
INV_URL="https://huggingface.co/buckets/ghollyer/STEM-Bank-26/resolve/_archive_inventory/metric_csvs/eels_dispersion_ev_per_channel.csv"

rm -rf "$WORK/trees"
mkdir -p "$WORK/trees" "$WORK/tails"
curl --fail --silent --show-error --location --max-time 300 --user-agent "$UA" \
  --output "$WORK/inventory.csv" "$INV_URL"

# The inventory does not say whether HQ dark correction was applied; read it
# from the last 64 KB of every candidate (the cube's ImageTags follow its Data).
while IFS=$'\t' read -r sfid url; do
  [[ -s "$WORK/tails/$sfid.bin" ]] && continue
  curl --fail --silent --show-error --location --max-time 120 --retry 5 --retry-delay 3 \
    --user-agent "$UA" --range -65536 --output "$WORK/tails/$sfid.bin" "$url"
done < <(python3 -I "$PY" candidates "$WORK/inventory.csv")
python3 -I "$PY" probe-tails "$WORK/inventory.csv" "$WORK/tails"

python3 -I "$PY" select "$WORK/inventory.csv" > "$WORK/selected.tsv"

while IFS=$'\t' read -r idx url; do
  page=0
  while [[ -n "$url" ]]; do
    out="$WORK/trees/tree_${idx}_${page}.json"
    curl --fail --silent --show-error --max-time 120 --retry 5 --retry-delay 3 --user-agent "$UA" \
      --dump-header "$out.hdr" --output "$out" "$url"
    url="$(grep -i '^link:' "$out.hdr" | sed -n 's/.*<\([^>]*\)>; *rel="next".*/\1/p' | tr -d '\r' || true)"
    page=$((page + 1))
  done
done < <(python3 -I "$PY" tree-urls "$WORK/inventory.csv")

python3 -I "$PY" make-pins "$WORK/inventory.csv" "$WORK/trees"
