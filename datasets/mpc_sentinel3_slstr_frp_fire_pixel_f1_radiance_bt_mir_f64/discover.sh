#!/usr/bin/env bash
# Metadata-only discovery that produced granules.tsv (the pinned plan read by
# download.sh).  For each fire-region x fire-season slot defined in
# scripts/select_granules.py it pages one STAC search on the Planetary
# Computer collection sentinel-3-slstr-frp-l2-netcdf, keeps NTC baseline-004
# FRP_in.nc items whose footprint centre lies in the slot box, and range-reads
# the first 32 KiB of the PROBE_PER_SLOT largest files (anonymous SAS) to get
# the fire count ('fires' dimension) and the processing identity
# (processing_baseline / source).  select_granules.py select then keeps
# IPF-SL-2-FRP 01.09 granules with >= 1,000 fires, greedy by fire count, at
# most 60 per slot, skipping same-day overlapping passes (start within 24 h and
# footprint centre within 500 km of an already chosen granule).
# No payload beyond 32 KiB per probed file is downloaded.
# Output: $DATA_DIR/logs/<id>/discover.<ts>.tsv (copy to granules.tsv to re-pin).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="mpc_sentinel3_slstr_frp_fire_pixel_f1_radiance_bt_mir_f64"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
OUT="$LOG_DIR/discover.$RUN_TS.tsv"
WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT
export PYTHONDONTWRITEBYTECODE=1

STAC="https://planetarycomputer.microsoft.com/api/stac/v1/search"
SAS_ENDPOINT="https://planetarycomputer.microsoft.com/api/sas/v1/token/sentinel3euwest/sentinel-3"
SELECT="$RECIPE_DIR/scripts/select_granules.py"
FRP="$RECIPE_DIR/scripts/frp.py"
JOBS="${DISCOVER_JOBS:-6}"

get_sas() {
  curl -fsSL --retry 5 --retry-all-errors --max-time 60 "$SAS_ENDPOINT" \
    | python3 -c 'import json,sys; print(json.load(sys.stdin)["token"].lstrip("?"))'
}

: > "$WORK/candidates.tsv"
: > "$WORK/probes.tsv"
mkdir -p "$WORK/prefix"
for slot in $(python3 "$SELECT" slots); do
  body="$(python3 "$SELECT" body "$slot")"
  pages=()
  n=0
  while [ -n "$body" ]; do
    n=$((n + 1))
    curl -fsS --retry 5 --retry-all-errors --max-time 180 -X POST -H 'Content-Type: application/json' \
      -d "$body" "$STAC" -o "$WORK/$slot.$n.json"
    pages+=("$WORK/$slot.$n.json")
    body="$(python3 "$SELECT" next "$WORK/$slot.$n.json")"
  done
  python3 "$SELECT" collect "$slot" "${pages[@]}" > "$WORK/$slot.cand.tsv"
  cat "$WORK/$slot.cand.tsv" >> "$WORK/candidates.tsv"
  SAS_QS="$(get_sas)"
  export SAS_QS WORK
  cut -f2,9 "$WORK/$slot.cand.tsv" | xargs -P "$JOBS" -n 2 sh -c \
    'curl -fsS --retry 5 --retry-all-errors --max-time 120 -r 0-32767 -o "$WORK/prefix/$0.bin" "$1?$SAS_QS"'
  cut -f2 "$WORK/$slot.cand.tsv" | sed "s|^|$WORK/prefix/|; s|\$|.bin|" | xargs python3 "$FRP" probe >> "$WORK/probes.tsv"
  rm -f "$WORK"/prefix/*.bin "$WORK/$slot".*.json
  echo "slot=$slot pages=$n probed=$(wc -l < "$WORK/$slot.cand.tsv")" >&2
done
SAS_QS=""
python3 "$SELECT" select "$WORK/candidates.tsv" "$WORK/probes.tsv" > "$OUT"
cp "$WORK/probes.tsv" "$LOG_DIR/discover.$RUN_TS.probes.tsv"
cp "$WORK/candidates.tsv" "$LOG_DIR/discover.$RUN_TS.candidates.tsv"
echo "wrote $OUT rows=$(($(wc -l < "$OUT") - 1)) bytes=$(awk -F'\t' 'NR>1 {s+=$10} END {print s}' "$OUT")"
