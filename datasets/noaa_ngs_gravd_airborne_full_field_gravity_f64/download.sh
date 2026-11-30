#!/usr/bin/env bash
# Download the 54 pinned NOAA NGS GRAV-D block zips (latest BETA release per
# block, pure 1 Hz blocks only; see sources.tsv and README.md) from
# https://geodesy.noaa.gov/pub/grav-d/<BLOCK>/.  Anonymous HTTPS only.
#
# Steps: fetch the per-block Apache listings and require every pinned zip to
# still be listed (warn if a newer BETA appears); fetch each zip with resumable
# curl (-C -, stall-bounded by --speed-limit/--speed-time, no --max-time) into a
# .part file, accept it only at the pinned byte size; then validate every zip:
# pinned main-member name, CRC32 and sizes, full inflate + CRC, sha256 (checked
# when pinned in sources.tsv, recorded in downloads/<id>/sha256.tsv), and a parse
# of the head rows (6/7 columns, 1 Hz cadence, 0.01 mGal lattice).
# Invalid zips are deleted so a re-run refetches them.  Re-runs skip valid zips.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in
  /*) DATA_ROOT="$DATA_DIR" ;;
  *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;;
esac
DATASET_ID="noaa_ngs_gravd_airborne_full_field_gravity_f64"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
SOURCES="$RECIPE_DIR/sources.tsv"
BASE_URL="https://geodesy.noaa.gov/pub/grav-d"
UA="openzl-public-datasets-gravd/1.0"
MAX_PASSES=6
PY="$RECIPE_DIR/scripts/gravd.py"
export PYTHONDONTWRITEBYTECODE=1

mkdir -p "$DOWNLOAD_DIR/zips" "$DOWNLOAD_DIR/listings" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

small_get() {  # url out
  curl --fail --silent --show-error --location \
    --retry 5 --retry-delay 3 --retry-all-errors --max-time 120 --max-filesize 5000000 \
    --user-agent "$UA" --output "$2.part" "$1"
  mv "$2.part" "$2"
}

# 1. Per-block listings: every pinned zip must still be published.
mapfile -t BLOCKS < <(tail -n +2 "$SOURCES" | cut -f1)
for b in "${BLOCKS[@]}"; do
  small_get "$BASE_URL/$b/" "$DOWNLOAD_DIR/listings/$b.html"
done
python3 "$PY" listing-check --sources "$SOURCES" --listing-dir "$DOWNLOAD_DIR/listings"

# 2. Resumable zip fetches, accepted only at the pinned size.
fetch_pass() {
  local pending=0
  while IFS=$'\t' read -r block zip size _rest; do
    [ "$block" = "block" ] && continue
    local final="$DOWNLOAD_DIR/zips/$zip" part="$DOWNLOAD_DIR/zips/$zip.part"
    if [ -f "$final" ] && [ "$(stat -c %s "$final")" = "$size" ]; then
      continue
    fi
    rm -f "$final"
    if [ -f "$part" ] && [ "$(stat -c %s "$part")" -gt "$size" ]; then
      echo "oversized partial $zip; restarting"
      rm -f "$part"
    fi
    if [ ! -f "$part" ] || [ "$(stat -c %s "$part")" != "$size" ]; then
      echo "[$(date -Is)] fetch $block $zip ($size bytes)"
      curl --fail --silent --show-error --location -C - \
        --retry 10 --retry-delay 5 --retry-all-errors \
        --connect-timeout 30 --speed-limit 1024 --speed-time 120 \
        --max-filesize 200000000 \
        --user-agent "$UA" --output "$part" "$BASE_URL/$block/$zip" \
        || echo "curl failed for $zip; will retry"
    fi
    if [ -f "$part" ] && [ "$(stat -c %s "$part")" = "$size" ]; then
      mv "$part" "$final"
    else
      pending=$((pending + 1))
    fi
  done < "$SOURCES"
  return "$pending"
}

done_ok=0
for pass in $(seq 1 "$MAX_PASSES"); do
  if fetch_pass; then
    echo "zips complete after pass=$pass"
    done_ok=1
    break
  fi
  echo "pass=$pass incomplete; retrying"
done
if [ "$done_ok" != 1 ]; then
  echo "FATAL: zips still incomplete after $MAX_PASSES passes" >&2
  exit 1
fi

# 3. Semantic validation of every zip.
python3 "$PY" check-downloads --sources "$SOURCES" --downloads "$DOWNLOAD_DIR" --delete-bad

echo "[$(date -Is)] download done dataset=$DATASET_ID bytes=$(du -sb "$DOWNLOAD_DIR" | cut -f1)"
