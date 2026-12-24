#!/usr/bin/env bash
# Fetch City of Austin "Radar Traffic Counts" (data.austintexas.gov view
# i626-g7ub, Public Domain, historical, rowsUpdatedAt 1631190607 = 2021-09-09)
# one SoQL CSV request per Wavetronix detector (86 detectors):
#
#   /resource/i626-g7ub.csv?$select=row_id,year,month,day,hour,minute,volume,occupancy
#     &$where=detid=N&$order=year,month,day,hour,minute,row_id&$limit=200000
#
# No deep $offset paging over the 6.8M-row table: the largest detector has
# 110,931 rows, so each detector fits in one page; a response that reaches
# $limit is rejected as truncated. Responses are kept gzip-encoded as sent
# (about 2-3 MB per detector, ~190 MB total).
#
# Validation:
#   * view metadata: licenseId PUBLIC_DOMAIN, rowsUpdatedAt pinned, column types
#   * a GROUP BY detid query taken now (count, sum and max of volume and
#     occupancy) must equal scripts/pinned_detectors.tsv
#   * each detector file: exact header, 32-hex row_id, integer-valued fields
#     ('26.0' or '26'), volume/occupancy 0..255, strict
#     (year,month,day,hour,minute,row_id) order, and row count, sums and maxima
#     equal to the pinned values for that detid
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="austin_wavetronix_radar_15min_lane_volume_occupancy_u8"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
DET_DIR="$DOWNLOAD_DIR/detectors"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
PARALLEL="${AUSTIN_RADAR_PARALLEL:-4}"
export PYTHONDONTWRITEBYTECODE=1
BASE="https://data.austintexas.gov"
META_URL="$BASE/api/views/i626-g7ub.json"
GROUP_URL="$BASE/resource/i626-g7ub.json?\$select=detid,count(*)%20as%20n,sum(volume)%20as%20sv,sum(occupancy)%20as%20so,max(volume)%20as%20mv,max(occupancy)%20as%20mo&\$group=detid&\$order=detid&\$limit=1000"

mkdir -p "$DET_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT parallel=$PARALLEL"

CHECK="$RECIPE_DIR/scripts/dlcheck.py"

# 1. View metadata: licence, version pin, column types.
curl -fsSL --retry 5 --retry-delay 5 --retry-all-errors --max-time 120 \
  -o "$DOWNLOAD_DIR/view_metadata.json.part" "$META_URL"
python3 -B -I "$CHECK" meta "$DOWNLOAD_DIR/view_metadata.json.part"
mv "$DOWNLOAD_DIR/view_metadata.json.part" "$DOWNLOAD_DIR/view_metadata.json"

# 2. Download-time per-detector totals must equal the pins.
curl -fsS -g --retry 5 --retry-delay 10 --retry-all-errors --max-time 600 \
  -o "$DOWNLOAD_DIR/detector_groups.json.part" "$GROUP_URL"
python3 -B -I "$CHECK" groups "$DOWNLOAD_DIR/detector_groups.json.part"
mv "$DOWNLOAD_DIR/detector_groups.json.part" "$DOWNLOAD_DIR/detector_groups.json"

# 3. One request per detector.
export DET_DIR CHECK BASE

fetch_det() {
  local detid="$1"
  local dest
  dest="$DET_DIR/$(printf 'det_%03d.csv.gz' "$detid")"
  local part="$dest.part"
  if [[ -f "$dest" ]]; then
    return 0
  fi
  rm -f "$part" "$part.gz"
  local url="$BASE/resource/i626-g7ub.csv?\$select=row_id,year,month,day,hour,minute,volume,occupancy&\$where=detid=${detid}&\$order=year,month,day,hour,minute,row_id&\$limit=200000"
  local t0=$SECONDS
  if ! curl -fsS -g -H 'Accept-Encoding: gzip' --retry 8 --retry-delay 20 --retry-all-errors \
        --connect-timeout 60 --speed-limit 1 --speed-time 600 -o "$part" "$url" </dev/null; then
    echo "FATAL: request failed for detid=$detid" >&2
    rm -f "$part"
    return 1
  fi
  # Keep the server's gzip body; if it ever answers uncompressed, gzip locally.
  if [[ "$(head -c 2 "$part" | od -An -tx1 | tr -d ' \n')" != "1f8b" ]]; then
    gzip -n -c "$part" > "$part.gz" && mv "$part.gz" "$part"
  fi
  local rows
  if ! rows="$(python3 -B -I "$CHECK" det "$part" "$detid")"; then
    echo "FATAL: invalid payload for detid=$detid (kept as $part.bad)" >&2
    mv "$part" "$part.bad"
    return 1
  fi
  mv "$part" "$dest"
  echo "[$(date -Is)] ok detid=$detid rows=$rows bytes=$(stat -c %s "$dest") seconds=$((SECONDS - t0))"
}
export -f fetch_det

if ! python3 -B -I "$CHECK" detids | xargs -P "$PARALLEL" -I{} bash -c 'fetch_det "$1"' _ {}; then
  echo "FATAL: some detector requests failed; re-run download.sh to resume (finished detectors are kept)" >&2
  exit 1
fi

# 4. Completeness and checksums.
python3 -B -I "$CHECK" totals "$DET_DIR" "$DOWNLOAD_DIR/download_summary.json"

du -sb "$DOWNLOAD_DIR" | awk '{print "download bytes " $1}'
echo "[$(date -Is)] download done dataset=$DATASET_ID"
