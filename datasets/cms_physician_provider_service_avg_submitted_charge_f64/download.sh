#!/usr/bin/env bash
# CMS Medicare Physician & Other Practitioners - by Provider and Service, DY2013-DY2024.
# 1. Fetch the data.cms.gov DCAT catalog (identity + license evidence).
# 2. Page the data-api v1 endpoint of each pinned data-year dataset with the projection
#    Rndrng_NPI,HCPCS_Cd,Place_Of_Srvc,Avg_Sbmtd_Chrg (5,000 rows per page), for the
#    leading 1,000,000 rows (offsets 0..995000) in published order. Every page is
#    validated before it is kept, so re-runs resume per page.
# 3. Prove the API order equals the published CSV order: a 128 KB head range of the pinned
#    CSV must equal the first API rows, and a CSV window located by NPI bisection (16 KB
#    range probes) must contain the last kept API row preceded by >= 2,000 identical rows.
# No names or addresses are requested from the API. The CSV ranges (which do contain
# provider names/addresses) are only parsed for the four key/value fields.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="cms_physician_provider_service_avg_submitted_charge_f64"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
UA="openzl-public-datasets-cms-physvc/1.0"
API="https://data.cms.gov/data-api/v1/dataset"
CATALOG_URL="https://data.cms.gov/data.json"
PAGE_SIZE=5000
ROWS_PER_YEAR=1000000
COLUMNS="Rndrng_NPI,HCPCS_Cd,Place_Of_Srvc,Avg_Sbmtd_Chrg"
HEAD_BYTES=131072
PROBE_BYTES=16384
BISECT_STOP=1048576
WINDOW_PAD=3145728
PY=(python3 -I "$RECIPE_DIR/scripts/physvc.py")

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

# fetch_range <url> <first> <last> <out> <pinned_total>: exact-length range, checked Content-Range total.
fetch_range() {
  local url="$1" first="$2" last="$3" out="$4" pinned="$5" hdr total want got
  hdr="$out.headers"
  "${CURL_RANGE[@]}" --range "$first-$last" --dump-header "$hdr" --output "$out.part" "$url"
  total="$(tr -d '\r' < "$hdr" | awk 'tolower($1)=="content-range:"{split($3,a,"/"); t=a[2]} END{print t}')"
  if [ "$total" != "$pinned" ]; then
    echo "FATAL: CSV total size '$total' != pinned $pinned ($url)" >&2
    exit 1
  fi
  want=$(( last - first + 1 ))
  got="$(wc -c < "$out.part" | tr -d ' ')"
  if [ "$got" != "$want" ]; then
    echo "FATAL: CSV range $first-$last returned $got bytes, expected $want" >&2
    exit 1
  fi
  mv "$out.part" "$out"
  rm -f "$hdr"
}

# 1. DCAT catalog (~18 MB): identity, accessLevel and license of every pinned year.
cat_json="$DOWNLOAD_DIR/data.json"
"${CURL_SMALL[@]}" --max-filesize 200000000 --output "$cat_json.part" "$CATALOG_URL"
mv "$cat_json.part" "$cat_json"
"${PY[@]}" validate-catalog --catalog "$cat_json" --evidence-out "$DOWNLOAD_DIR/catalog_evidence.json"

# 2. Per data year: stats, pages, CSV head, CSV anchor window, year check.
npages=$(( ROWS_PER_YEAR / PAGE_SIZE ))
while IFS=$'\t' read -r -u 3 year uuid found csv_bytes csv_url; do
  ydir="$DOWNLOAD_DIR/api/dy$year"
  mkdir -p "$ydir"
  "${CURL_SMALL[@]}" --output "$ydir/stats.json" "$API/$uuid/data/stats"
  got="$(python3 -I -c 'import json,sys; print(json.load(open(sys.argv[1]))["found_rows"])' "$ydir/stats.json")"
  if [ "$got" != "$found" ]; then
    echo "FATAL: DY$year ($uuid) found_rows $got != pinned $found (release changed; re-pin scripts/years.tsv)" >&2
    exit 1
  fi
  echo "DY$year uuid=$uuid found_rows=$found keeping leading $ROWS_PER_YEAR rows in $npages pages"
  fetched=0
  for (( i = 0; i < npages; i++ )); do
    off=$(( i * PAGE_SIZE ))
    out="$ydir/$(printf 'p%07d.json' "$off")"
    [ -s "$out" ] && continue
    ok=0
    for attempt in 1 2 3; do
      if "${CURL_SMALL[@]}" --output "$out.part" \
           "$API/$uuid/data?size=$PAGE_SIZE&offset=$off&column=$COLUMNS" \
         && "${PY[@]}" validate-page --page "$out.part"; then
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

  # Raw CSV ranges contain provider names and addresses: each is reduced to the four
  # key/value fields immediately and deleted (also on any exit, via the trap).
  raw="$ydir/csv_range.raw"
  trap 'rm -f "$raw" "$raw.part" "$raw.headers"' EXIT

  # Published-order evidence (a): CSV head.
  if [ ! -s "$ydir/csv_head.tsv" ]; then
    fetch_range "$csv_url" 0 $(( HEAD_BYTES - 1 )) "$raw" "$csv_bytes"
    "${PY[@]}" csv-extract --blob "$raw" --mode head --header-json "$ydir/csv_header.json" --out "$ydir/csv_head.tsv"
    rm -f "$raw"
  fi

  # Published-order evidence (b): CSV window around the last kept row, located by NPI bisection.
  if [ ! -s "$ydir/csv_anchor.tsv" ]; then
    target="$("${PY[@]}" target-npi --pages-dir "$ydir")"
    lo=0; hi=$csv_bytes; steps=0
    while (( hi - lo > BISECT_STOP )); do
      mid=$(( (lo + hi) / 2 ))
      fetch_range "$csv_url" "$mid" $(( mid + PROBE_BYTES - 1 )) "$raw" "$csv_bytes"
      npi="$("${PY[@]}" csv-npi-at --blob "$raw")"
      rm -f "$raw"
      if (( 10#$npi < 10#$target )); then lo=$mid; else hi=$mid; fi
      steps=$(( steps + 1 ))
    done
    wfirst=$(( lo > WINDOW_PAD ? lo - WINDOW_PAD : 0 ))
    wlast=$(( hi + WINDOW_PAD - 1 )); (( wlast < csv_bytes )) || wlast=$(( csv_bytes - 1 ))
    echo "  DY$year anchor NPI=$target bisection steps=$steps window=$wfirst-$wlast"
    fetch_range "$csv_url" "$wfirst" "$wlast" "$raw" "$csv_bytes"
    "${PY[@]}" csv-extract --blob "$raw" --mode window --header-json "$ydir/csv_header.json" --out "$ydir/csv_anchor.tsv"
    rm -f "$raw"
    printf '{"target_npi":"%s","first_byte":%d,"last_byte":%d,"bisection_steps":%d}\n' \
      "$target" "$wfirst" "$wlast" "$steps" > "$ydir/csv_anchor.json"
  fi

  if ! "${PY[@]}" validate-year --year "$year" --pages-dir "$ydir" --stats "$ydir/stats.json" \
         --csv-head "$ydir/csv_head.tsv" --csv-anchor "$ydir/csv_anchor.tsv"; then
    # Keep the validated pages (resume), but drop the CSV evidence so a re-run re-derives it.
    rm -f "$ydir/csv_head.tsv" "$ydir/csv_header.json" "$ydir/csv_anchor.tsv" "$ydir/csv_anchor.json"
    echo "FATAL: DY$year failed the year-level order/uniqueness checks" >&2
    exit 1
  fi
done 3< <("${PY[@]}" years)

echo "downloaded_bytes=$(du -sb "$DOWNLOAD_DIR" | cut -f1)"
echo "[$(date -Is)] download done dataset=$DATASET_ID"
