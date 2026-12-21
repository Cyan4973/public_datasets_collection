#!/usr/bin/env bash
# One-off documentation of how items.tsv was resolved (run 2026-12-21).
# Crawls the full RISE catalog-item listing sequentially (90 pages of 100;
# the listing ignores parameterId filters), pausing between pages because
# the server answers bursts with empty replies, then summarizes it with
# scripts/discover.py. Not part of the download/build path.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) ;; *) DATA_DIR="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="usbr_rise_daily_reservoir_storage_af_u32"
OUT_DIR="$DATA_DIR/extracted/$DATASET_ID/catalog_pages"
LOG_DIR="$DATA_DIR/logs/$DATASET_ID"
mkdir -p "$OUT_DIR" "$LOG_DIR"
exec > >(tee "$LOG_DIR/discover.latest.log") 2>&1

BASE="https://data.usbr.gov/rise/api/catalog-item?itemsPerPage=100&page="
LAST_PAGE="${LAST_PAGE:-90}"
for page in $(seq 1 "$LAST_PAGE"); do
  out="$OUT_DIR/p$page.json"
  [[ -s "$out" ]] && continue
  for attempt in 1 2 3 4 5 6; do
    if curl -sS --max-time 120 --retry 3 --retry-delay 10 --retry-all-errors \
         -H 'Accept: application/vnd.api+json' -o "$out.part" "$BASE$page" \
       && python3 -I -c 'import json,sys; json.load(open(sys.argv[1]))["data"]' "$out.part"; then
      mv "$out.part" "$out"; break
    fi
    echo "page $page attempt $attempt failed; sleeping 30 s"; sleep 30
  done
  [[ -s "$out" ]] || { echo "page $page failed"; exit 1; }
  sleep 2
done
python3 -I "$RECIPE_DIR/scripts/discover.py" "$OUT_DIR" > "$OUT_DIR/../storage_af_items.tsv"
cat "$OUT_DIR/../storage_af_items.tsv"
