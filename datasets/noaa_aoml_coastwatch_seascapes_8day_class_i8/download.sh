#!/usr/bin/env bash
# Fetch the 31 pinned 8-day global seascape composites (every 36th time index
# 0..1080 of SEASCAPE_8DAY_360) from the NOAA AOML CoastWatch ERDDAP as
# netCDF-3 griddap subsets holding only CLASS at full resolution
# (1 x 3600 x 7200 bytes, ~25.97 MB per file), plus the time axis CSV used to
# confirm the pinned stamps.  Every file is structurally and semantically
# validated before it is kept; per-file sha256s are recorded in sha256.tsv.
#
# ERDDAP builds each response on the fly (chunked transfer, no checksum, a
# per-request 'history' attribute), so a partial response cannot be resumed
# reliably: an incomplete or invalid file is deleted and re-fetched whole on
# the next pass.  Transfers are stall-bounded (--speed-limit/--speed-time),
# never wall-clock bounded, and requests are sequential with a pause.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in
  /*) DATA_ROOT="$DATA_DIR" ;;
  *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;;
esac
DATASET_ID="noaa_aoml_coastwatch_seascapes_8day_class_i8"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
LIST="$RECIPE_DIR/composites.tsv"
LIST_SHA256="c3ad2383e11bde7016c95fb791f8b317a83781e4529fe13da0c5d80f9d0e4bab"
PY="$RECIPE_DIR/scripts/seascapes.py"
AXIS_URL="https://cwcgom.aoml.noaa.gov/erddap/griddap/noaa_aoml_seascapes_8day_360.csv?time"
UA="openzl-public-datasets-seascapes/1.0"
MAX_PASSES=5
PAUSE_SECONDS=3

mkdir -p "$DOWNLOAD_DIR/nc" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

actual="$(sha256sum "$LIST" | cut -d' ' -f1)"
if [ "$actual" != "$LIST_SHA256" ]; then
  echo "FATAL: composites.tsv sha256 $actual != pinned $LIST_SHA256" >&2
  exit 1
fi
python3 -I "$PY" selftest

CURL=(curl --fail --silent --show-error --location --globoff
  --retry 10 --retry-delay 5 --retry-all-errors --connect-timeout 30
  --speed-limit 1024 --speed-time 120 --user-agent "$UA")

# Time axis (~23 KB): the pinned stamps must still sit at their indices.
"${CURL[@]}" -o "$DOWNLOAD_DIR/time_axis.csv.part" "$AXIS_URL"
mv "$DOWNLOAD_DIR/time_axis.csv.part" "$DOWNLOAD_DIR/time_axis.csv"
python3 -I "$PY" check-axis --axis "$DOWNLOAD_DIR/time_axis.csv" --list "$LIST"

plan="$DOWNLOAD_DIR/plan.tsv"
for pass in $(seq 1 "$MAX_PASSES"); do
  python3 -I "$PY" plan --list "$LIST" --downloads "$DOWNLOAD_DIR" --out "$plan"
  if [ ! -s "$plan" ]; then
    echo "all composites present after pass=$pass"
    break
  fi
  echo "[$(date -Is)] pass=$pass fetching=$(wc -l < "$plan") composites"
  while IFS=$'\t' read -r name url; do
    part="$DOWNLOAD_DIR/nc/$name.part"
    rm -f "$part"
    echo "[$(date -Is)] GET $url"
    if "${CURL[@]}" -o "$part" "$url" < /dev/null \
        && python3 -I "$PY" check-file --list "$LIST" --name "$name" --path "$part" < /dev/null; then
      mv "$part" "$DOWNLOAD_DIR/nc/$name"
    else
      echo "WARN: $name failed or invalid on pass=$pass; will retry" >&2
      rm -f "$part"
    fi
    sleep "$PAUSE_SECONDS"
  done < "$plan"
  [ "$pass" -lt "$MAX_PASSES" ] && sleep 30
done
python3 -I "$PY" plan --list "$LIST" --downloads "$DOWNLOAD_DIR" --out "$plan"
if [ -s "$plan" ]; then
  echo "FATAL: composites still missing or invalid after $MAX_PASSES passes:" >&2
  cat "$plan" >&2
  exit 1
fi
rm -f "$plan"

# Re-validate everything (structure, attributes, axes, value domain 0..33,
# fill < 80 %, >= 20 classes) and record file + payload sha256s.
python3 -I "$PY" check-downloads --list "$LIST" --downloads "$DOWNLOAD_DIR"
echo "[$(date -Is)] download done dataset=$DATASET_ID"
