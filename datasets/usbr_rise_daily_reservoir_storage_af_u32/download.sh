#!/usr/bin/env bash
# Fetch the pinned RISE daily Lake/Reservoir Storage (af) result CSVs, one
# catalog item at a time with pauses (the RISE server answers request bursts
# with empty replies), plus each item's catalog JSON and the DOI copyright
# notice. Every payload is validated semantically; re-running skips files
# that already validated.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) ;; *) DATA_DIR="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="usbr_rise_daily_reservoir_storage_af_u32"
DOWNLOAD_DIR="$DATA_DIR/downloads/$DATASET_ID"
LOG_DIR="$DATA_DIR/logs/$DATASET_ID"
ITEMS="$RECIPE_DIR/items.tsv"
RISE="$RECIPE_DIR/scripts/rise.py"

# Pinned query window: full period of record through the end of water year 2026.
AFTER="1900-01-01"
BEFORE="2026-09-30"
API="https://data.usbr.gov/rise/api"
UA="openzl-public-datasets-usbr-rise-storage/1.0"
PAUSE_S=6

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID before=$BEFORE"

fetch() {  # fetch <url> <out> <accept-header>; small files, bounded time
  local url="$1" out="$2" accept="$3"
  curl --fail --silent --show-error --location --compressed \
    --retry 5 --retry-delay 20 --retry-all-errors \
    --connect-timeout 30 --max-time 900 --speed-limit 512 --speed-time 120 \
    --max-filesize 200000000 --user-agent "$UA" -H "Accept: $accept" \
    --output "$out" "$url"
}

# --- License evidence -------------------------------------------------------
RIGHTS_FILE="$DOWNLOAD_DIR/doi_copyright.html"
if [[ ! -s "$RIGHTS_FILE" ]]; then
  fetch "https://www.doi.gov/copyright" "$RIGHTS_FILE.part" "text/html"
  mv "$RIGHTS_FILE.part" "$RIGHTS_FILE"
fi
python3 -I - "$RIGHTS_FILE" <<'PY'
import html, re, sys
text = open(sys.argv[1], encoding="utf-8", errors="replace").read()
text = re.sub(r"\s+", " ", html.unescape(re.sub(r"(?s)<[^>]+>", " ", text))).lower()
needle = "materials produced by federal agencies are in the public domain and may be reproduced without permission"
if needle not in text:
    raise SystemExit("DOI public-domain statement not found in doi_copyright.html")
print("rights_validation=ok")
PY

# --- Per-item catalog JSON and result CSV ----------------------------------
INVENTORY="$DOWNLOAD_DIR/download_inventory.jsonl"
: > "$INVENTORY.tmp"
failures=0
while IFS=$'\t' read -r -u 3 item_id source_code loc_code loc_name _rows _sha; do
  [[ "$item_id" == "item_id" || -z "$item_id" ]] && continue
  cat_file="$DOWNLOAD_DIR/catalog_item_${item_id}.json"
  csv_file="$DOWNLOAD_DIR/rise_storage_af_${item_id}.csv"
  echo "[$(date -Is)] item $item_id ($loc_name, $source_code)"

  ok=0
  for attempt in 1 2 3 4 5; do
    if [[ ! -s "$cat_file" ]]; then
      if ! fetch "$API/catalog-item/$item_id" "$cat_file.part" "application/vnd.api+json"; then
        rm -f "$cat_file.part"
        echo "  catalog attempt $attempt: transport failure / empty reply; sleeping 60 s"
        sleep 60; continue
      fi
      mv "$cat_file.part" "$cat_file"
    fi
    if python3 -I "$RISE" validate-catalog "$ITEMS" "$item_id" "$cat_file"; then ok=1; break; fi
    echo "  catalog attempt $attempt: invalid catalog JSON; sleeping 60 s"
    rm -f "$cat_file"; sleep 60
  done
  if [[ $ok -ne 1 ]]; then echo "  FAILED catalog item $item_id"; failures=$((failures + 1)); continue; fi
  sleep "$PAUSE_S"

  url="$API/result/download?type=csv&itemId=${item_id}&after=${AFTER}&before=${BEFORE}&filename=rise_${item_id}&order=ASC"
  ok=0
  for attempt in 1 2 3 4 5 6; do
    if [[ ! -s "$csv_file" ]]; then
      rm -f "$csv_file.part"
      if ! fetch "$url" "$csv_file.part" "text/csv" || [[ ! -s "$csv_file.part" ]]; then
        rm -f "$csv_file.part"
        echo "  csv attempt $attempt: transport failure / empty reply; sleeping 90 s"
        sleep 90; continue
      fi
      mv "$csv_file.part" "$csv_file"
    fi
    set +e
    summary="$(python3 -I "$RISE" validate-csv "$ITEMS" "$item_id" "$csv_file" "$BEFORE")"
    rc=$?
    set -e
    if [[ $rc -eq 0 ]]; then
      printf '%s\n' "$summary" >> "$INVENTORY.tmp"; echo "  $summary"; ok=1; break
    elif [[ $rc -eq 3 ]]; then
      echo "  $summary"
      echo "  pin mismatch for item $item_id: upstream revised the provisional series; not retrying"
      break
    fi
    echo "  csv attempt $attempt: invalid payload; refetching after 90 s"
    rm -f "$csv_file"; sleep 90
  done
  if [[ $ok -ne 1 ]]; then echo "  FAILED csv item $item_id"; failures=$((failures + 1)); fi
  sleep "$PAUSE_S"
done 3< "$ITEMS"

mv "$INVENTORY.tmp" "$INVENTORY"
du -sb "$DOWNLOAD_DIR"
if [[ $failures -ne 0 ]]; then
  echo "[$(date -Is)] download FAILED: $failures item(s) did not validate"
  exit 1
fi
echo "[$(date -Is)] download done dataset=$DATASET_ID items=$(wc -l < "$INVENTORY")"
