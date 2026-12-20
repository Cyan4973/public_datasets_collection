#!/usr/bin/env bash
# Document how the pinned station-day list (sources.tsv) was resolved.
#
# For each candidate station of the Amsterdam Science Park cluster and each
# day of March 2020 this fetches, from the public anonymous HiSPARC API:
#   /api/station/<n>/<Y>/<M>/<D>/             station info (scintillator count)
#   /api/station/<n>/config/<Y>/<M>/<D>/      DAQ config (firmware, trigger)
#   /api/station/<n>/num_events/<Y>/<M>/<D>/  event count of that day
# and then runs scripts/discover.py, which applies the selection rule and
# writes sources.tsv. Small JSON/text responses only (~1,000 requests, <1 MB).
# Run once on 2026-12-20; download.sh does NOT re-run it.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="hisparc_station_shower_trigger_ext_timestamp_ns_u64"
DISC_DIR="${DISCOVER_DIR:-$DATA_ROOT/discover/$DATASET_ID}"
API="https://data.hisparc.nl/api"
UA="openzl-public-datasets-hisparc/1.0"
STATIONS="502 503 504 505 507 508 509 510 511 512 513 514"
export PYTHONDONTWRITEBYTECODE=1

mkdir -p "$DISC_DIR"
get() { # url out
  [[ -s "$2" ]] && return 0
  curl -fsS --retry 5 --retry-delay 3 --retry-all-errors --max-time 60 -A "$UA" -o "$2.part" "$1"
  mv "$2.part" "$2"
  sleep 0.2
}
for s in $STATIONS; do
  for d in $(seq 1 31); do
    get "$API/station/$s/2020/3/$d/" "$DISC_DIR/info_${s}_2020-03-$(printf %02d "$d").json"
    get "$API/station/$s/config/2020/3/$d/" "$DISC_DIR/config_${s}_2020-03-$(printf %02d "$d").json"
    get "$API/station/$s/num_events/2020/3/$d/" "$DISC_DIR/num_${s}_2020-03-$(printf %02d "$d").txt"
  done
done
python3 -I "$RECIPE_DIR/scripts/discover.py" "$DISC_DIR" "$STATIONS" > "$RECIPE_DIR/sources.tsv"
echo "wrote $RECIPE_DIR/sources.tsv ($(($(wc -l < "$RECIPE_DIR/sources.tsv") - 1)) station-days)"
