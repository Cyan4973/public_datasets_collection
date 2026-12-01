#!/usr/bin/env bash
# Fetch the NGSIM US-101 and I-80 trajectory rows (projected to
# :id, vehicle_id, frame_id, global_time, global_x, global_y) from the public
# Socrata SODA 2.1 CSV endpoint of data.transportation.gov dataset 8ect-6jqj.
#
# Paging is keyset-based on the unique ordering key (vehicle_id, global_time,
# :id), 50,000 rows per page; (vehicle_id, global_time) alone is not unique
# because the US-101 table carries 704,000 exact duplicate rows. Every page is
# written to a .part file, validated (header, integer/decimal syntax, 100 ms
# grid, pinned value ranges, strict key order across pages) and then renamed.
# Re-runs revalidate stored pages and resume after the last complete one.
# The per-location totals must equal the pinned server counts
# (us-101 4,802,933; i-80 4,566,387) and the live server count.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in
  /*) DATA_ROOT="$DATA_DIR" ;;
  *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;;
esac
DATASET_ID="dot_ngsim_freeway_vehicle_trajectory_xy_f64"
VIEW_ID="8ect-6jqj"
HOST="https://data.transportation.gov"
CSV_ENDPOINT="$HOST/resource/$VIEW_ID.csv"
JSON_ENDPOINT="$HOST/resource/$VIEW_ID.json"
META_URL="$HOST/api/views/$VIEW_ID.json"
PAGE_LIMIT=50000
SELECT='$select=:id,vehicle_id,frame_id,global_time,global_x,global_y'
ORDER='$order=vehicle_id,global_time,:id'
declare -A EXPECTED_ROWS=([us-101]=4802933 [i-80]=4566387)
LOCATIONS=(us-101 i-80)

DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
HELPER=(python3 -I "$RECIPE_DIR/scripts/ngsim_pages.py")
CURL_COMMON=(curl --fail --silent --show-error --location
  --retry 10 --retry-delay 10 --retry-all-errors
  --speed-limit 1024 --speed-time 180)

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

# View metadata: license and data-update stamp.
"${CURL_COMMON[@]}" --output "$DOWNLOAD_DIR/view_metadata.json.part" "$META_URL"
"${HELPER[@]}" check-meta "$DOWNLOAD_DIR/view_metadata.json.part"
mv "$DOWNLOAD_DIR/view_metadata.json.part" "$DOWNLOAD_DIR/view_metadata.json"

for loc in "${LOCATIONS[@]}"; do
  expected="${EXPECTED_ROWS[$loc]}"
  server_json="$("${CURL_COMMON[@]}" -G "$JSON_ENDPOINT" \
    --data-urlencode '$select=count(*) AS n' \
    --data-urlencode "\$where=location='$loc'")"
  server_count="$(printf '%s' "$server_json" | python3 -I -c 'import json,sys; print(int(json.load(sys.stdin)[0]["n"]))')"
  if [[ "$server_count" != "$expected" ]]; then
    echo "server count for $loc is $server_count, pinned $expected" >&2
    exit 1
  fi
  echo "server count ok location=$loc rows=$server_count"

  page_dir="$DOWNLOAD_DIR/pages/$loc"
  mkdir -p "$page_dir"
  rm -f "$page_dir"/*.part
  n=0
  total=0
  cursor=()
  while true; do
    page="$page_dir/$(printf 'page_%05d.csv' "$n")"
    if [[ -f "$page" ]]; then
      read -r rows last_id last_v last_t < <("${HELPER[@]}" check-page "$loc" "$page" "${cursor[@]}")
      status=cached
    else
      if (( ${#cursor[@]} == 0 )); then
        where="location='$loc'"
      else
        cid="${cursor[0]}"; cv="${cursor[1]}"; ct="${cursor[2]}"
        where="location='$loc' AND (vehicle_id > $cv OR (vehicle_id = $cv AND (global_time > $ct OR (global_time = $ct AND :id > '$cid'))))"
      fi
      "${CURL_COMMON[@]}" -G "$CSV_ENDPOINT" \
        --data-urlencode "$SELECT" \
        --data-urlencode "\$where=$where" \
        --data-urlencode "$ORDER" \
        --data-urlencode "\$limit=$PAGE_LIMIT" \
        --output "$page.part"
      if ! read -r rows last_id last_v last_t < <("${HELPER[@]}" check-page "$loc" "$page.part" "${cursor[@]}"); then
        echo "rejecting invalid page $page.part" >&2
        exit 1
      fi
      if [[ -z "${rows:-}" ]]; then
        echo "rejecting invalid page $page.part" >&2
        exit 1
      fi
      mv "$page.part" "$page"
      status=fetched
    fi
    total=$((total + rows))
    if (( n % 10 == 0 )) || (( rows < PAGE_LIMIT )); then
      echo "[$(date -Is)] location=$loc page=$n rows=$rows total=$total status=$status"
    fi
    if (( rows < PAGE_LIMIT )); then
      break
    fi
    cursor=("$last_id" "$last_v" "$last_t")
    n=$((n + 1))
  done
  if [[ "$total" != "$expected" ]]; then
    echo "location $loc: downloaded $total rows != expected $expected" >&2
    exit 1
  fi
  echo "location done location=$loc pages=$((n + 1)) rows=$total"
done

"${HELPER[@]}" check-downloads --data-root "$DATA_ROOT"
du -sb "$DOWNLOAD_DIR" | awk '{print "download bytes " $1}'
echo "[$(date -Is)] download done dataset=$DATASET_ID"
