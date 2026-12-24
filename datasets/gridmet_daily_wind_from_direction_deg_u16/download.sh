#!/usr/bin/env bash
# Download the six pinned gridMET (METDATA) annual daily wind-from-direction
# files th_{1980,1990,2000,2010,2021,2024}.nc (~168 MB total) from the
# Northwest Knowledge Network, plus the Climatology Lab gridMET page that
# carries the CC0 dedication.  Anonymous HTTPS only; no other variables.
#
# Every file is HEAD-checked against its pinned Content-Length, ETag and
# Last-Modified before transfer (upstream reprocessing is fatal), fetched
# resumably into a .part file, checked for size / HDF5 signature / pinned
# sha256 (once pinned), then fully decoded: every selected day must give a
# valid 585x1386 UInt16 field (scripts/gridmet_th.py check-downloads, which
# also records sha256.observed.tsv).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in
  /*) DATA_ROOT="$DATA_DIR" ;;
  *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;;
esac
DATASET_ID="gridmet_daily_wind_from_direction_deg_u16"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
BASE_URL="https://www.northwestknowledge.net/metdata/data"
LICENSE_URL="https://www.climatologylab.org/gridmet.html"
UA="openzl-public-datasets-gridmet-th/1.0"
PY="$RECIPE_DIR/scripts/gridmet_th.py"
export PYTHONDONTWRITEBYTECODE=1

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

# 1. Licence evidence: gridMET page with the CC0 dedication (checked in step 3).
rm -f "$DOWNLOAD_DIR/gridmet.html.part"
curl --fail --silent --show-error --location --retry 5 --retry-delay 5 --retry-all-errors \
  --connect-timeout 60 --max-time 120 --max-filesize 5000000 --user-agent "$UA" \
  --output "$DOWNLOAD_DIR/gridmet.html.part" "$LICENSE_URL"
mv "$DOWNLOAD_DIR/gridmet.html.part" "$DOWNLOAD_DIR/gridmet.html"

# 2. The six annual files.  First drop any annual file that is no longer
#    pinned (th_2020.nc was dropped: its last_permanent_slice=306 means
#    Nov-Dec 2020 are still provisional), so only declared resources remain.
pinned=" $(python3 "$PY" years | tr '\n' ' ') "
for stale in "$DOWNLOAD_DIR"/th_*.nc "$DOWNLOAD_DIR"/th_*.nc.part "$DOWNLOAD_DIR"/th_*.nc.head; do
  [ -e "$stale" ] || continue
  y="$(basename "$stale" | sed -E 's/^th_([0-9]{4})\.nc.*$/\1/')"
  case "$pinned" in
    *" $y "*) ;;
    *) echo "removing unpinned $stale"; rm -f "$stale" ;;
  esac
done
for year in $(python3 "$PY" years); do
  name="th_$year.nc"
  final="$DOWNLOAD_DIR/$name"
  part="$final.part"
  if [ -f "$final" ] && python3 "$PY" check-file --year "$year" --path "$final"; then
    echo "have $name"
    continue
  fi
  rm -f "$final"
  headers="$DOWNLOAD_DIR/$name.head"
  curl --fail --silent --show-error --location --head --retry 5 --retry-delay 5 --retry-all-errors \
    --connect-timeout 60 --max-time 120 --user-agent "$UA" --dump-header "$headers" \
    --output /dev/null "$BASE_URL/$name"
  python3 "$PY" check-head --year "$year" --headers "$headers"
  rm -f "$headers"
  want="$(python3 "$PY" size --year "$year")"
  have=0
  [ -f "$part" ] && have="$(stat -c %s "$part")"
  if [ "$have" -gt "$want" ]; then
    echo "discarding oversized partial $part ($have > $want)"
    rm -f "$part"
    have=0
  fi
  if [ "$have" -lt "$want" ]; then
    echo "[$(date -Is)] fetching $name (have=$have want=$want)"
    curl --fail --silent --show-error --location --retry 10 --retry-delay 5 --retry-all-errors \
      --connect-timeout 60 --speed-limit 1024 --speed-time 120 --continue-at - \
      --user-agent "$UA" --output "$part" "$BASE_URL/$name"
  fi
  if ! python3 "$PY" check-file --year "$year" --path "$part"; then
    rm -f "$part"
    echo "FATAL: $name failed validation; partial removed, re-run to refetch" >&2
    exit 1
  fi
  mv "$part" "$final"
done

# 3. Semantic check: licence statement present; every file structurally valid
#    (coordinates, attributes, complete chunk set) and every selected day
#    decodes to a valid field; records observed sha256.
python3 "$RECIPE_DIR/scripts/selftest_gridmet.py"
python3 "$PY" check-downloads --downloads "$DOWNLOAD_DIR"

echo "[$(date -Is)] download done dataset=$DATASET_ID"
