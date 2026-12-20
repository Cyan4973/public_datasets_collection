#!/usr/bin/env bash
# Fetch the 2024 SDOT paid parking occupancy rows (data.seattle.gov view
# snbb-v8b9, Public Domain) for the 630 pinned blockfaces in
# scripts/selected_blockfaces.tsv, one SoQL request per calendar day:
#
#   /resource/snbb-v8b9.csv?$select=sourceelementkey,occupancydatetime,paidoccupancy
#     &$where=occupancydatetime between 'D T00:00:00' and 'D T23:59:59'
#             AND parkingcategory='Paid Parking' AND sourceelementkey in (<630 keys>)
#     &$order=sourceelementkey,occupancydatetime&$limit=1000000
#
# Why per day and not per blockface: a per-blockface full-year query takes
# about 150 s server-side (no index on sourceelementkey), while a one-day
# window with the 630-key IN list returns ~460k rows in about 30 s. 366
# requests, 4 in parallel. Responses are stored gzip-encoded as sent by the
# server (about 1.4 MB per paid day, ~450 MB total). Each day file is
# validated (header, key set, whole-minute timestamps on that date, integer
# 0..255 values, strict (key, time) order, row count below $limit) before it
# is moved into place; finally per-blockface row counts, paidoccupancy sums
# and maxima over all days must equal the pinned group-query values.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="seattle_sdot_paid_parking_blockface_minute_occupancy_u8"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
DAYS_DIR="$DOWNLOAD_DIR/days"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
PARALLEL="${SDOT_PARALLEL:-4}"
export PYTHONDONTWRITEBYTECODE=1
META_URL="https://data.seattle.gov/api/views/snbb-v8b9.json"

mkdir -p "$DAYS_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT parallel=$PARALLEL"

CHECK="$RECIPE_DIR/scripts/dlcheck.py"

# 1. View metadata: licence, pinned rowsUpdatedAt, column types.
curl -fsSL --retry 5 --retry-delay 5 --retry-all-errors --max-time 120 \
  -o "$DOWNLOAD_DIR/view_metadata.json.part" "$META_URL"
python3 -B -I "$CHECK" meta "$DOWNLOAD_DIR/view_metadata.json.part"
mv "$DOWNLOAD_DIR/view_metadata.json.part" "$DOWNLOAD_DIR/view_metadata.json"

# 2. One request per 2024 calendar day.
KEYS="$(python3 -B -I "$CHECK" keys)"
export DAYS_DIR CHECK KEYS

fetch_day() {
  local d="$1"
  local dest="$DAYS_DIR/$d.csv.gz"
  local part="$dest.part"
  if [[ -f "$dest" ]]; then
    return 0
  fi
  rm -f "$part" "$part.gz"
  local url="https://data.seattle.gov/resource/snbb-v8b9.csv?\$select=sourceelementkey,occupancydatetime,paidoccupancy&\$where=occupancydatetime%20between%20'${d}T00:00:00'%20and%20'${d}T23:59:59'%20AND%20parkingcategory='Paid%20Parking'%20AND%20sourceelementkey%20in%20(${KEYS})&\$order=sourceelementkey,occupancydatetime&\$limit=1000000"
  local t0=$SECONDS
  if ! curl -fsS -g -H 'Accept-Encoding: gzip' --retry 8 --retry-delay 20 --retry-all-errors \
        --connect-timeout 60 --speed-limit 1 --speed-time 900 -o "$part" "$url" </dev/null; then
    echo "FATAL: request failed for $d" >&2
    rm -f "$part"
    return 1
  fi
  # Keep the server's gzip body; if it ever answers uncompressed, gzip locally.
  if [[ "$(head -c 2 "$part" | od -An -tx1 | tr -d ' \n')" != "1f8b" ]]; then
    gzip -n -c "$part" > "$part.gz" && mv "$part.gz" "$part"
  fi
  local rows
  if ! rows="$(python3 -B -I "$CHECK" day "$part" "$d")"; then
    echo "FATAL: invalid payload for $d (kept as $part.bad)" >&2
    mv "$part" "$part.bad"
    return 1
  fi
  mv "$part" "$dest"
  echo "[$(date -Is)] ok $d rows=$rows bytes=$(stat -c %s "$dest") seconds=$((SECONDS - t0))"
}
export -f fetch_day

if ! python3 -B -I "$CHECK" dates | xargs -P "$PARALLEL" -I{} bash -c 'fetch_day "$1"' _ {}; then
  echo "FATAL: some day requests failed; re-run download.sh to resume (finished days are kept)" >&2
  exit 1
fi

# 3. Cross-day totals against the pinned per-blockface group-query values.
python3 -B -I "$CHECK" totals "$DAYS_DIR" "$DOWNLOAD_DIR/download_summary.json"

du -sb "$DOWNLOAD_DIR" | awk '{print "download bytes " $1}'
echo "[$(date -Is)] download done dataset=$DATASET_ID"
