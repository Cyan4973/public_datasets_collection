#!/usr/bin/env bash
# Fetch the UDOT + Panasonic CVDE SPaT table (data.transportation.gov view
# iq8k-ytf6, CC0 1.0) as gzip-compressed SODA CSV shards, one per
# (intersection_id, UTC day, UTC hour):
#   1. view JSON: licence (CC0_10) and rowsUpdatedAt (pinned 1751878801)
#   2. live count(*) per (date_utc, intersection_id), compared with the pins
#   3. 495 hourly shards ($select=tmstp_utc,msg_id,intersection_states,
#      $where on intersection_id + date_utc + a tmstp_utc hour window,
#      $order=tmstp_utc,msg_id). Each shard is requested with
#      'Accept-Encoding: gzip' and stored exactly as received (*.csv.gz,
#      ~0.8-2 MB each; ~65 MB raw each, ~32 GB raw in total, so we never
#      decompress to disk: no curl --compressed). Every shard is fully
#      decoded and checked (header, row count == pinned hourly count,
#      timestamps non-decreasing inside the hour window (a few distinct
#      messages share one tmstp_utc and are all kept), unique msg_id,
#      parseable J2735 MovementState JSON) before the .part file is renamed.
# Socrata can end a response early with HTTP 200, hence the exact row-count
# check. API responses cannot be resumed, so a failed shard is re-fetched
# whole (up to 6 attempts). Validated shards carry a <file>.ok sidecar
# (sha256 + rows) so re-runs skip them. Expected total ~0.9 GB.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="udot_panasonic_cvde_spat_signal_group_min_end_time_u16"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
PARALLEL="${SPAT_PARALLEL:-3}"
export PYTHONDONTWRITEBYTECODE=1
CHECK=(python3 -B -I "$RECIPE_DIR/scripts/dlcheck.py")
BASE="https://data.transportation.gov"
VIEW="iq8k-ytf6"
SMALL=(curl -fsS -L --retry 8 --retry-delay 10 --retry-all-errors --connect-timeout 60 --compressed)

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT parallel=$PARALLEL"

# 1. Licence evidence and table-version pin (small JSON; not hash-pinned since
#    Socrata rewrites view statistics, but licenseId/rowsUpdatedAt are checked).
"${SMALL[@]}" --max-time 300 -o "$DOWNLOAD_DIR/view.json.part" "$BASE/api/views/$VIEW.json"
"${CHECK[@]}" meta "$DOWNLOAD_DIR/view.json.part"
mv "$DOWNLOAD_DIR/view.json.part" "$DOWNLOAD_DIR/view.json"

# 2. Live per-intersection-day count(*) compared with the pins.
"${SMALL[@]}" --max-time 900 -G "$BASE/resource/$VIEW.json" \
  --data-urlencode '$select=date_utc,intersection_id,count(*) as n' \
  --data-urlencode '$group=date_utc,intersection_id' \
  --data-urlencode '$order=date_utc,intersection_id' \
  --data-urlencode '$limit=1000' \
  -o "$DOWNLOAD_DIR/day_counts.json.part"
"${CHECK[@]}" daycounts "$DOWNLOAD_DIR/day_counts.json.part"
mv "$DOWNLOAD_DIR/day_counts.json.part" "$DOWNLOAD_DIR/day_counts.json"

# 3. Hourly shards, PARALLEL at a time.
rm -f "$DOWNLOAD_DIR"/*.part
export DOWNLOAD_DIR RECIPE_DIR BASE VIEW
"${CHECK[@]}" shards > "$DOWNLOAD_DIR/shards.tsv"
set +e
tr '\n' '\0' < "$DOWNLOAD_DIR/shards.tsv" | xargs -0 -P "$PARALLEL" -n 1 bash "$RECIPE_DIR/scripts/fetch_shard.sh"
xrc=$?
set -e
if (( xrc != 0 )); then
  echo "FATAL: at least one shard could not be fetched and validated (xargs rc=$xrc); re-run to resume" >&2
  exit 1
fi

# 4. Completeness: every pinned shard present with a matching .ok sidecar.
: > "$DOWNLOAD_DIR/SHA256SUMS.part"
missing=0
while IFS=$'\t' read -r iid day hour n fname where; do
  if ! "${CHECK[@]}" cached "$DOWNLOAD_DIR/$fname"; then
    echo "MISSING or unverified: $fname" >&2
    missing=$((missing + 1))
    continue
  fi
  read -r sha rows < "$DOWNLOAD_DIR/$fname.ok"
  if [[ "$rows" != "$n" ]]; then
    echo "ROWCOUNT mismatch in sidecar: $fname $rows != $n" >&2
    missing=$((missing + 1))
    continue
  fi
  printf '%s  %s\n' "$sha" "$fname" >> "$DOWNLOAD_DIR/SHA256SUMS.part"
done < "$DOWNLOAD_DIR/shards.tsv"
if (( missing != 0 )); then
  echo "FATAL: $missing shards missing or unverified" >&2
  exit 1
fi
mv "$DOWNLOAD_DIR/SHA256SUMS.part" "$DOWNLOAD_DIR/SHA256SUMS"
echo "shards: $(wc -l < "$DOWNLOAD_DIR/SHA256SUMS") validated"
du -sb "$DOWNLOAD_DIR" | awk '{print "download bytes " $1}'
echo "[$(date -Is)] download done dataset=$DATASET_ID"
