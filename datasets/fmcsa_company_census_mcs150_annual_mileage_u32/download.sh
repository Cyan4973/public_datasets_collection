#!/usr/bin/env bash
# Fetch dot_number + mcs150_mileage of every carrier in the FMCSA MCMIS
# Company Census File (data.transportation.gov Socrata view az4n-8mr2, US
# federal government work) whose MCS-150 mileage year is exactly one of the
# strings '2000'..'2025', one year at a time, as keyset-paged SODA CSV pages
# ($order=dot_number, dot_number > last, $limit=50000; never $offset).
# Only these two columns are requested; dot_number is used for ordering and
# paging only and is never emitted. No names, phones or addresses are fetched.
#
# The census is live (updated daily), so nothing can be sha256-pinned in
# advance. Instead:
#   - per year, server count(*) and count(mcs150_mileage) with the same $where
#     are taken before AND after paging; the fetched row / non-empty counts
#     must equal both, else the year is refetched (up to 3 attempts);
#   - every page is validated (exact header, two fields, dot_number strictly
#     increasing integers);
#   - after all years, the census-wide $group=mcs150_mileage_year table is
#     fetched; every kept year's fetched row count must equal its group count
#     from that same run. Years that disagree (the table was refreshed
#     mid-run) are discarded and refetched, up to 3 passes.
# Fetch time, rowsUpdatedAt, counts and per-page size/sha256 are written to
# downloads/<id>/<year>/year_summary.json, fetch_summary.tsv and
# year_groups.tsv (which also logs the rows excluded by the year rule).
set -euo pipefail
shopt -s inherit_errexit

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="fmcsa_company_census_mcs150_annual_mileage_u32"
HOST="https://data.transportation.gov"
VIEW_URL="$HOST/api/views/az4n-8mr2.json"
CSV_URL="$HOST/resource/az4n-8mr2.csv"
JSON_URL="$HOST/resource/az4n-8mr2.json"
FIRST_YEAR=2000
LAST_YEAR=2025
PAGE_LIMIT=50000
MAX_ATTEMPTS=3
MAX_PASSES=3
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
PY="python3 -I $RECIPE_DIR/scripts/fmcsa.py"

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID years=$FIRST_YEAR-$LAST_YEAR"

CURL_SMALL=(curl --fail --silent --show-error --location --max-time 600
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

year_where() { printf "mcs150_mileage_year='%04d'" "$1"; }

server_counts() {  # server_counts <where> <tmpfile> -> prints "n nm"
  "${CURL_SMALL[@]}" --get --output "$2" "$JSON_URL" \
    --data-urlencode "\$select=count(*) as n, count(mcs150_mileage) as nm" \
    --data-urlencode "\$where=$1"
  $PY parse-count --file "$2"
}

fetch_year() {  # fetch_year <year>
  local year="$1" ydir="$DOWNLOAD_DIR/$1" where ok=0 attempt
  where="$(year_where "$year")"
  for attempt in $(seq 1 "$MAX_ATTEMPTS"); do
    rm -rf "$ydir"; mkdir -p "$ydir"
    local fetched_utc rua_before rua_after counts n_before nm_before n_after nm_after
    fetched_utc="$(date -u -Is)"
    rua_before="$(fetch_view "$ydir/.view.json")"
    counts="$(server_counts "$where" "$ydir/.count_before.json")"
    read -r n_before nm_before <<<"$counts"
    echo "year=$year attempt=$attempt server count(*)=$n_before count(mcs150_mileage)=$nm_before"
    local last=0 page=0 rows_total=0 nonnull_total=0 pf pv rows nonnull newlast
    while :; do
      page=$((page + 1))
      pf="$ydir/$(printf 'page_%05d.csv' "$page")"
      "${CURL_PAGE[@]}" --get --output "$pf.part" "$CSV_URL" \
        --data-urlencode "\$select=dot_number,mcs150_mileage" \
        --data-urlencode "\$where=$where AND dot_number > $last" \
        --data-urlencode "\$order=dot_number" \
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
    read -r n_after nm_after <<<"$counts"
    rua_after="$(fetch_view "$ydir/.view.json")"
    rm -f "$ydir/.view.json" "$ydir/.count_before.json" "$ydir/.count_after.json"
    echo "year=$year attempt=$attempt fetched rows=$rows_total nonnull=$nonnull_total; server after count(*)=$n_after count(mcs150_mileage)=$nm_after rowsUpdatedAt=$rua_before/$rua_after"
    if [ "$rows_total" = "$n_before" ] && [ "$rows_total" = "$n_after" ] \
       && [ "$nonnull_total" = "$nm_before" ] && [ "$nonnull_total" = "$nm_after" ]; then
      $PY year-summary --year-dir "$ydir" --year "$year" --where "$where" --fetched-utc "$fetched_utc" \
        --rua-before "$rua_before" --rua-after "$rua_after" --server-n "$n_after" --server-nm "$nm_after" \
        --fetched-rows "$rows_total" --fetched-nonnull "$nonnull_total" --attempt "$attempt"
      ok=1; break
    fi
    echo "year=$year attempt=$attempt count mismatch (census moved or paging broken); refetching"
    sleep 30
  done
  if [ "$ok" != "1" ]; then
    echo "FATAL: year $year: fetched counts never matched server counts after $MAX_ATTEMPTS attempts" >&2
    exit 1
  fi
}

# Liveness + rights check.
RUA_START="$(fetch_view "$DOWNLOAD_DIR/view_metadata.json")"
echo "view az4n-8mr2 Rights=public Publisher=FMCSA rowsUpdatedAt=$RUA_START ($(date -u -d "@$RUA_START" -Is))"

if [ "${FORCE_DOWNLOAD:-0}" = "1" ]; then
  for year in $(seq "$FIRST_YEAR" "$LAST_YEAR"); do rm -rf "${DOWNLOAD_DIR:?}/$year"; done
  rm -f "$DOWNLOAD_DIR/year_groups.tsv" "$DOWNLOAD_DIR/year_groups.json"
fi

consistent=0
for pass in $(seq 1 "$MAX_PASSES"); do
  for year in $(seq "$FIRST_YEAR" "$LAST_YEAR"); do
    ydir="$DOWNLOAD_DIR/$year"
    if [ -s "$ydir/year_summary.json" ]; then
      echo "cache_hit year=$year $(python3 -I -c 'import json,sys; s=json.load(open(sys.argv[1])); print("rows=%d nonnull=%d pages=%d fetched=%s" % (s["fetched_rows"], s["fetched_nonnull"], len(s["pages"]), s["fetched_utc"]))' "$ydir/year_summary.json")"
      continue
    fi
    fetch_year "$year"
  done
  # Census-wide year group table from this run.
  "${CURL_SMALL[@]}" --get --output "$DOWNLOAD_DIR/year_groups.json.part" "$JSON_URL" \
    --data-urlencode "\$select=mcs150_mileage_year as y, count(*) as n" \
    --data-urlencode "\$group=mcs150_mileage_year" \
    --data-urlencode "\$order=mcs150_mileage_year" \
    --data-urlencode "\$limit=50000"
  mv "$DOWNLOAD_DIR/year_groups.json.part" "$DOWNLOAD_DIR/year_groups.json"
  groups="$($PY parse-groups --file "$DOWNLOAD_DIR/year_groups.json" --out "$DOWNLOAD_DIR/year_groups.tsv")"
  bad=""
  while read -r gy gn; do
    fn="$(python3 -I -c 'import json,sys; print(json.load(open(sys.argv[1]))["fetched_rows"])' "$DOWNLOAD_DIR/$gy/year_summary.json")"
    if [ "$fn" != "$gn" ]; then
      echo "pass=$pass year=$gy fetched rows=$fn but group count=$gn (census refreshed mid-run)"
      bad="$bad $gy"
    fi
  done <<<"$groups"
  if [ -z "$bad" ]; then consistent=1; break; fi
  for gy in $bad; do rm -rf "${DOWNLOAD_DIR:?}/$gy"; done
  echo "pass=$pass refetching years:$bad"
done
if [ "$consistent" != "1" ]; then
  echo "FATAL: per-year counts never matched the census-wide group table after $MAX_PASSES passes" >&2
  exit 1
fi
echo "year group table (kept years + excluded groups):"
cat "$DOWNLOAD_DIR/year_groups.tsv"

RUA_END="$(fetch_view "$DOWNLOAD_DIR/view_metadata.json")"
python3 -I - "$DOWNLOAD_DIR" "$FIRST_YEAR" "$LAST_YEAR" "$RUA_START" "$RUA_END" <<'PY'
import json, sys
from pathlib import Path
d, y0, y1, rs, re_ = Path(sys.argv[1]), int(sys.argv[2]), int(sys.argv[3]), sys.argv[4], sys.argv[5]
lines = ["year\tfetched_utc\trows_updated_at\tserver_count_rows\tserver_count_mileage\tpages\tpage_bytes"]
tot_rows = tot_nm = tot_bytes = 0
for y in range(y0, y1 + 1):
    s = json.loads((d / str(y) / "year_summary.json").read_text())
    b = sum(p["size_bytes"] for p in s["pages"])
    lines.append(f"{y}\t{s['fetched_utc']}\t{s['rows_updated_at_after']}\t{s['server_count_rows']}\t"
                 f"{s['server_count_mileage']}\t{len(s['pages'])}\t{b}")
    tot_rows += s["server_count_rows"]; tot_nm += s["server_count_mileage"]; tot_bytes += b
(d / "fetch_summary.tsv").write_text("\n".join(lines) + "\n")
print("\n".join(lines))
print(f"rowsUpdatedAt start={rs} end={re_} total_rows={tot_rows} total_mileage={tot_nm} page_bytes={tot_bytes}")
PY
echo "[$(date -Is)] download done dataset=$DATASET_ID bytes=$(du -sb "$DOWNLOAD_DIR" | cut -f1)"
