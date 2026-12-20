#!/usr/bin/env bash
# Fetch the USDOT ITS JPO AMCD Basic Safety Message table (data.transportation.gov
# view eezi-v4pm, CC BY-SA 3.0) as one SODA CSV export per (obu_id, test_no):
#   - Socrata metadata v1 + view JSON (licence evidence, re-checked every run)
#   - live server-side count(*) group-by over (obu_id, test_no), compared with
#     the 60 pinned groups / 2,593,113 rows in scripts/pins.py
#   - 60 CSV exports with the 16-column projection in scripts/pins.py
#     (:id, obu_id, test_no, time_received, mode_of_transmission and the
#     Part-I payload: latitude .. brake_applied_status), $order=time_received,:id,
#     $limit=200000 (largest group 72,400 rows, so no paging); each is
#     validated (exact header, field count, obu/test on every row, unique :id,
#     non-decreasing time_received, numeric fields, exact row count == server
#     count(*)) before the .part file is renamed.
# Only speed and heading are emitted; the other payload fields are a local
# message-identity key for collapsing multi-RSU relay copies.
# About 460 MB in total (~178 bytes/row). Files are 4-13 MB, so each is
# re-fetched whole on failure rather than resumed.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="usdot_amcd_bsm_heading_speed_codes_u16"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
export PYTHONDONTWRITEBYTECODE=1
CHECK=(python3 -B -I "$RECIPE_DIR/scripts/dlcheck.py")
BASE="https://data.transportation.gov"
VIEW="eezi-v4pm"
CURL=(curl -fsS -L --retry 8 --retry-delay 10 --retry-all-errors --connect-timeout 60 --speed-limit 1024 --speed-time 120 --compressed)

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

# 1. Licence evidence (not hash-pinned: Socrata rewrites view statistics).
"${CURL[@]}" --max-time 120 -o "$DOWNLOAD_DIR/metadata_v1.json.part" "$BASE/api/views/metadata/v1/$VIEW"
"${CURL[@]}" --max-time 120 -o "$DOWNLOAD_DIR/view.json.part" "$BASE/api/views/$VIEW.json"
"${CHECK[@]}" meta "$DOWNLOAD_DIR/metadata_v1.json.part" "$DOWNLOAD_DIR/view.json.part"
mv "$DOWNLOAD_DIR/metadata_v1.json.part" "$DOWNLOAD_DIR/metadata_v1.json"
mv "$DOWNLOAD_DIR/view.json.part" "$DOWNLOAD_DIR/view.json"

# 2. Live per-group count(*) (truncation guard), compared with the pins.
"${CURL[@]}" --max-time 300 -G "$BASE/resource/$VIEW.json" \
  --data-urlencode '$select=obu_id,test_no,count(*) as n' \
  --data-urlencode '$group=obu_id,test_no' \
  --data-urlencode '$order=obu_id,test_no' \
  --data-urlencode '$limit=1000' \
  -o "$DOWNLOAD_DIR/group_counts.json.part"
"${CHECK[@]}" groups "$DOWNLOAD_DIR/group_counts.json.part"
mv "$DOWNLOAD_DIR/group_counts.json.part" "$DOWNLOAD_DIR/group_counts.json"

# 3. One CSV export per (obu_id, test_no). Earlier 6-column exports
#    (bsm_obuNNN_testT.csv) are removed so they can never be mistaken for the
#    current projection.
rm -f "$DOWNLOAD_DIR"/bsm_obu*_test*.csv "$DOWNLOAD_DIR"/bsm_obu*_test*.csv.part
SELECT="$("${CHECK[@]}" select)"
: > "$DOWNLOAD_DIR/SHA256SUMS.part"
while IFS=$'\t' read -r obu test n fname; do
  dest="$DOWNLOAD_DIR/$fname"
  if [[ -f "$dest" ]] && "${CHECK[@]}" csv "$dest" "$obu" "$test" "$n" >/dev/null 2>&1; then
    echo "cached $fname"
  else
    ok=0
    for attempt in 1 2 3 4; do
      echo "[$(date -Is)] fetching $fname (obu $obu test $test, $n rows, attempt $attempt)"
      rm -f "$dest.part"
      if "${CURL[@]}" --max-time 1800 -G "$BASE/resource/$VIEW.csv" \
          --data-urlencode "\$select=$SELECT" \
          --data-urlencode "\$where=obu_id=$obu AND test_no=$test" \
          --data-urlencode '$order=time_received,:id' \
          --data-urlencode '$limit=200000' \
          -o "$dest.part" </dev/null \
        && "${CHECK[@]}" csv "$dest.part" "$obu" "$test" "$n"; then
        mv "$dest.part" "$dest"
        ok=1
        break
      fi
      sleep $((attempt * 15))
    done
    if (( ok == 0 )); then
      echo "FATAL: could not fetch a valid $fname" >&2
      exit 1
    fi
  fi
  printf '%s  %s\n' "$(sha256sum "$dest" | awk '{print $1}')" "$fname" >> "$DOWNLOAD_DIR/SHA256SUMS.part"
done < <("${CHECK[@]}" keys)
mv "$DOWNLOAD_DIR/SHA256SUMS.part" "$DOWNLOAD_DIR/SHA256SUMS"

nfiles=$(find "$DOWNLOAD_DIR" -maxdepth 1 -name 'bsm16_obu*_test*.csv' | wc -l)
if [[ "$nfiles" -ne 60 ]]; then
  echo "FATAL: expected 60 group CSVs, found $nfiles" >&2
  exit 1
fi
du -sb "$DOWNLOAD_DIR" | awk '{print "download bytes " $1}'
echo "[$(date -Is)] download done dataset=$DATASET_ID"
