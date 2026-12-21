#!/usr/bin/env bash
# CMS Medicare Part D Prescribers - by Provider, DY2013-DY2024: fetch the
# data.cms.gov DCAT catalog (identity + license evidence), then page the
# data-api v1 endpoint of each pinned data-year dataset with the column
# projection Prscrbr_NPI,Tot_Day_Suply (5,000 rows per page, published row
# order). Each page is validated before it is kept, so re-runs resume per page.
# A 128 KB head and tail range of each pinned CSV is fetched to prove that the
# API row order equals the published file order.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="cms_partd_prescriber_total_day_supply_u32"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
UA="openzl-public-datasets-cms-partd/1.0"
API="https://data.cms.gov/data-api/v1/dataset"
CATALOG_URL="https://data.cms.gov/data.json"
PAGE_SIZE=5000
COLUMNS="Prscrbr_NPI,Tot_Day_Suply"
RANGE_BYTES=131072
PY=(python3 -I "$RECIPE_DIR/scripts/partd.py")

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

CURL_SMALL=(curl --fail --silent --show-error --location --compressed
  --retry 10 --retry-delay 5 --retry-all-errors --connect-timeout 30
  --speed-limit 1024 --speed-time 60 --max-time 600 --user-agent "$UA")
# CSV byte ranges: no --compressed, so the range applies to the identity encoding.
CURL_RANGE=(curl --fail --silent --show-error --location
  --retry 10 --retry-delay 5 --retry-all-errors --connect-timeout 30
  --speed-limit 1024 --speed-time 60 --max-time 600 --user-agent "$UA")

# 1. DCAT catalog (~18 MB): identity, accessLevel and license of every pinned year.
cat_json="$DOWNLOAD_DIR/data.json"
"${CURL_SMALL[@]}" --max-filesize 200000000 --output "$cat_json.part" "$CATALOG_URL"
mv "$cat_json.part" "$cat_json"
"${PY[@]}" validate-catalog --catalog "$cat_json" --evidence-out "$DOWNLOAD_DIR/catalog_evidence.json"

# 2. Per data year: stats, pages, end-of-data probe, CSV head/tail, year check.
while IFS=$'\t' read -r -u 3 year uuid found csv_bytes csv_url; do
  ydir="$DOWNLOAD_DIR/api/dy$year"
  mkdir -p "$ydir"
  "${CURL_SMALL[@]}" --output "$ydir/stats.json" "$API/$uuid/data/stats"
  got="$(python3 -I -c 'import json,sys; print(json.load(open(sys.argv[1]))["found_rows"])' "$ydir/stats.json")"
  if [ "$got" != "$found" ]; then
    echo "FATAL: DY$year ($uuid) found_rows $got != pinned $found (release changed; re-pin years.tsv)" >&2
    exit 1
  fi
  npages=$(( (found + PAGE_SIZE - 1) / PAGE_SIZE ))
  echo "DY$year uuid=$uuid found_rows=$found pages=$npages"
  fetched=0
  for (( i = 0; i < npages; i++ )); do
    off=$(( i * PAGE_SIZE ))
    expect=$(( found - off < PAGE_SIZE ? found - off : PAGE_SIZE ))
    out="$ydir/$(printf 'p%07d.json' "$off")"
    [ -s "$out" ] && continue
    ok=0
    for attempt in 1 2 3; do
      if "${CURL_SMALL[@]}" --output "$out.part" \
           "$API/$uuid/data?size=$PAGE_SIZE&offset=$off&column=$COLUMNS" \
         && "${PY[@]}" validate-page --page "$out.part" --expect "$expect"; then
        mv "$out.part" "$out"; ok=1; break
      fi
      echo "warn: DY$year offset=$off attempt $attempt failed; retrying" >&2
      sleep $(( attempt * 10 ))
    done
    if [ "$ok" != 1 ]; then
      rm -f "$out.part"
      echo "FATAL: DY$year offset=$off: page failed validation 3 times (short, empty or malformed)" >&2
      exit 1
    fi
    fetched=$(( fetched + 1 ))
    if (( fetched % 50 == 0 )); then echo "  DY$year fetched $fetched new pages (at offset $off)"; fi
  done
  echo "  DY$year pages complete (new this run: $fetched)"

  # The API must report no rows past found_rows.
  "${CURL_SMALL[@]}" --output "$ydir/end_probe.json" "$API/$uuid/data?size=10&offset=$found&column=$COLUMNS"
  if [ "$(tr -d ' \n\r' < "$ydir/end_probe.json")" != "[]" ]; then
    echo "FATAL: DY$year rows exist past found_rows=$found" >&2
    exit 1
  fi

  # Published-order evidence: head and tail byte ranges of the pinned CSV.
  for part in head tail; do
    if [ "$part" = head ]; then rng="0-$(( RANGE_BYTES - 1 ))"; else rng="$(( csv_bytes - RANGE_BYTES ))-$(( csv_bytes - 1 ))"; fi
    hdr="$ydir/csv_$part.headers"
    "${CURL_RANGE[@]}" --range "$rng" --dump-header "$hdr" --output "$ydir/csv_$part.part" "$csv_url"
    total="$(tr -d '\r' < "$hdr" | awk 'tolower($1)=="content-range:"{split($3,a,"/"); t=a[2]} END{print t}')"
    if [ "$total" != "$csv_bytes" ]; then
      echo "FATAL: DY$year CSV total size '$total' != pinned $csv_bytes ($csv_url)" >&2
      exit 1
    fi
    if [ "$(wc -c < "$ydir/csv_$part.part" | tr -d ' ')" != "$RANGE_BYTES" ]; then
      echo "FATAL: DY$year CSV $part range is not $RANGE_BYTES bytes" >&2
      exit 1
    fi
    mv "$ydir/csv_$part.part" "$ydir/csv_$part.bin"
  done

  "${PY[@]}" validate-year --year "$year" --pages-dir "$ydir" --stats "$ydir/stats.json" \
    --csv-head "$ydir/csv_head.bin" --csv-tail "$ydir/csv_tail.bin"
done 3< <("${PY[@]}" years)

echo "downloaded_bytes=$(du -sb "$DOWNLOAD_DIR" | cut -f1)"
echo "[$(date -Is)] download done dataset=$DATASET_ID"
