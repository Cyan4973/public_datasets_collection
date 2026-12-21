#!/usr/bin/env bash
# Fetch kenteken + catalogusprijs of every passenger car (voertuigsoort =
# 'Personenauto') in the RDW 'Gekentekende voertuigen' register (Socrata view
# m9d7-ebf2, Public Domain), one first-admission calendar year at a time,
# 2005-2025, as keyset-paged SODA CSV pages ($order=kenteken, kenteken > last,
# $limit=50000; never $offset).
#
# The register is live (updated daily), so nothing can be sha256-pinned in
# advance. Instead, for every year:
#   - the server counts count(*) and count(catalogusprijs) with the same
#     $where are taken before AND after the pages are fetched;
#   - every page is structurally validated (exact header, two fields,
#     6-char-ish uppercase kenteken strictly increasing, integer prices);
#   - the fetched row and non-null price counts must equal both server counts;
#     if the register moved during the year's fetch, the year is discarded and
#     refetched (up to 3 attempts).
# The fetch time, rowsUpdatedAt, per-year counts and per-page size/sha256 are
# written to downloads/<id>/<year>/year_summary.json and fetch_summary.tsv.
set -euo pipefail
shopt -s inherit_errexit

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="rdw_gekentekende_voertuigen_catalogusprijs_eur_u32"
HOST="https://opendata.rdw.nl"
VIEW_URL="$HOST/api/views/m9d7-ebf2.json"
CSV_URL="$HOST/resource/m9d7-ebf2.csv"
JSON_URL="$HOST/resource/m9d7-ebf2.json"
FIRST_YEAR=2005
LAST_YEAR=2025
PAGE_LIMIT=50000
MAX_ATTEMPTS=3
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
PY="python3 -I $RECIPE_DIR/scripts/rdw.py"

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID years=$FIRST_YEAR-$LAST_YEAR"

CURL_SMALL=(curl --fail --silent --show-error --location --max-time 300
  --retry 10 --retry-delay 5 --retry-all-errors
  -H "User-Agent: openzl-public-datasets-collection (recipe $DATASET_ID)")
# Bulk pages: stall-based limits, no hard --max-time.
CURL_PAGE=(curl --fail --silent --show-error --location
  --retry 10 --retry-delay 5 --retry-all-errors
  --speed-limit 1024 --speed-time 120 --connect-timeout 60
  -H "User-Agent: openzl-public-datasets-collection (recipe $DATASET_ID)")

fetch_view() {  # fetch_view <out> -> prints rowsUpdatedAt
  "${CURL_SMALL[@]}" --output "$1.part" "$VIEW_URL"
  mv "$1.part" "$1"
  $PY check-view --file "$1"
}

year_where() {  # SoQL $where for one first-admission calendar year
  local y="$1"
  printf "voertuigsoort='Personenauto' AND datum_eerste_toelating_dt >= '%04d-01-01T00:00:00' AND datum_eerste_toelating_dt < '%04d-01-01T00:00:00'" "$y" "$((y + 1))"
}

server_counts() {  # server_counts <where> <tmpfile> -> prints "n np"
  "${CURL_SMALL[@]}" --get --output "$2" "$JSON_URL" \
    --data-urlencode "\$select=count(*) as n, count(catalogusprijs) as np" \
    --data-urlencode "\$where=$1"
  $PY parse-count --file "$2"
}

# Liveness + license check.
RUA_START="$(fetch_view "$DOWNLOAD_DIR/view_metadata.json")"
echo "view m9d7-ebf2 license=PUBLIC_DOMAIN rowsUpdatedAt=$RUA_START ($(date -u -d "@$RUA_START" -Is))"

for year in $(seq "$FIRST_YEAR" "$LAST_YEAR"); do
  ydir="$DOWNLOAD_DIR/$year"
  if [ "${FORCE_DOWNLOAD:-0}" = "1" ]; then rm -rf "$ydir"; fi
  if [ -s "$ydir/year_summary.json" ]; then
    echo "cache_hit year=$year $(python3 -I -c 'import json,sys; s=json.load(open(sys.argv[1])); print("rows=%d nonnull=%d pages=%d fetched=%s" % (s["fetched_rows"], s["fetched_nonnull"], len(s["pages"]), s["fetched_utc"]))' "$ydir/year_summary.json")"
    continue
  fi
  where="$(year_where "$year")"
  ok=0
  for attempt in $(seq 1 "$MAX_ATTEMPTS"); do
    rm -rf "$ydir"; mkdir -p "$ydir"
    fetched_utc="$(date -u -Is)"
    rua_before="$(fetch_view "$ydir/.view.json")"
    counts="$(server_counts "$where" "$ydir/.count_before.json")"
    read -r n_before np_before <<<"$counts"
    echo "year=$year attempt=$attempt server count(*)=$n_before count(catalogusprijs)=$np_before"
    last=""; page=0; rows_total=0; nonnull_total=0
    while :; do
      page=$((page + 1))
      pf="$ydir/$(printf 'page_%05d.csv' "$page")"
      "${CURL_PAGE[@]}" --get --output "$pf.part" "$CSV_URL" \
        --data-urlencode "\$select=kenteken,catalogusprijs" \
        --data-urlencode "\$where=$where AND kenteken > '$last'" \
        --data-urlencode "\$order=kenteken" \
        --data-urlencode "\$limit=$PAGE_LIMIT"
      pv="$($PY validate-page --file "$pf.part" --after "$last" --limit "$PAGE_LIMIT")"
      read -r rows nonnull newlast <<<"$pv"
      case "$rows" in ''|*[!0-9]*) echo "FATAL: page validation gave no row count for $pf" >&2; exit 1 ;; esac
      if [ "$rows" = "0" ]; then rm -f "$pf.part"; break; fi
      mv "$pf.part" "$pf"
      rows_total=$((rows_total + rows)); nonnull_total=$((nonnull_total + nonnull)); last="$newlast"
      echo "  year=$year page=$page rows=$rows nonnull=$nonnull last=$last sha256=$(sha256sum "$pf" | cut -d' ' -f1)"
      if [ "$rows" -lt "$PAGE_LIMIT" ]; then break; fi
    done
    counts="$(server_counts "$where" "$ydir/.count_after.json")"
    read -r n_after np_after <<<"$counts"
    rua_after="$(fetch_view "$ydir/.view.json")"
    rm -f "$ydir/.view.json" "$ydir/.count_before.json" "$ydir/.count_after.json"
    echo "year=$year attempt=$attempt fetched rows=$rows_total nonnull=$nonnull_total; server after count(*)=$n_after count(catalogusprijs)=$np_after rowsUpdatedAt=$rua_before/$rua_after"
    if [ "$rows_total" = "$n_before" ] && [ "$rows_total" = "$n_after" ] \
       && [ "$nonnull_total" = "$np_before" ] && [ "$nonnull_total" = "$np_after" ]; then
      $PY year-summary --year-dir "$ydir" --year "$year" --where "$where" --fetched-utc "$fetched_utc" \
        --rua-before "$rua_before" --rua-after "$rua_after" --server-n "$n_after" --server-np "$np_after" \
        --fetched-rows "$rows_total" --fetched-nonnull "$nonnull_total" --attempt "$attempt"
      ok=1; break
    fi
    echo "year=$year attempt=$attempt count mismatch (register moved or paging broken); refetching"
    sleep 30
  done
  if [ "$ok" != "1" ]; then
    echo "FATAL: year $year: fetched counts never matched server counts after $MAX_ATTEMPTS attempts" >&2
    exit 1
  fi
done

RUA_END="$(fetch_view "$DOWNLOAD_DIR/view_metadata.json")"
python3 -I - "$DOWNLOAD_DIR" "$FIRST_YEAR" "$LAST_YEAR" "$RUA_START" "$RUA_END" <<'PY'
import json, sys
from pathlib import Path
d, y0, y1, rs, re_ = Path(sys.argv[1]), int(sys.argv[2]), int(sys.argv[3]), sys.argv[4], sys.argv[5]
lines = ["year\tfetched_utc\trows_updated_at\tserver_count_rows\tserver_count_catalogusprijs\tpages\tpage_bytes"]
tot_rows = tot_np = tot_bytes = 0
for y in range(y0, y1 + 1):
    s = json.loads((d / str(y) / "year_summary.json").read_text())
    b = sum(p["size_bytes"] for p in s["pages"])
    lines.append(f"{y}\t{s['fetched_utc']}\t{s['rows_updated_at_after']}\t{s['server_count_rows']}\t"
                 f"{s['server_count_catalogusprijs']}\t{len(s['pages'])}\t{b}")
    tot_rows += s["server_count_rows"]; tot_np += s["server_count_catalogusprijs"]; tot_bytes += b
(d / "fetch_summary.tsv").write_text("\n".join(lines) + "\n")
print("\n".join(lines))
print(f"rowsUpdatedAt start={rs} end={re_} total_rows={tot_rows} total_catalogusprijs={tot_np} page_bytes={tot_bytes}")
PY
echo "[$(date -Is)] download done dataset=$DATASET_ID bytes=$(du -sb "$DOWNLOAD_DIR" | cut -f1)"
