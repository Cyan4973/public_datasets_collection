#!/usr/bin/env bash
# Download Elexon BMRS FUELINST rows for the ten GB interconnector fuel types
# (INTFR INTIFA2 INTELEC INTNED INTNEM INTNSL INTVKL INTIRL INTEW INTGRNL) as
# CSV, in the 470 pinned 7-day publish windows starting 2017-01-01T00:00Z
# (the API refuses windows longer than 7 days).  One request per window covers
# all ten fuel types (repeated fuelType parameters).  Each response is
# written to a .part file, validated (exact header, 7 fields, Dataset FUELINST,
# FuelType in the interconnector set, integer Generation within int16,
# PublishTime inside the requested window, not a JSON/HTML error body), then
# renamed.  A failed validation keeps the body as <file>.rejected and exits
# non-zero.  Header-only windows (API outages) are accepted and logged; more
# than 5 of them is fatal.  Re-runs skip windows already validated.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in
  /*) DATA_ROOT="$DATA_DIR" ;;
  *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;;
esac
DATASET_ID="elexon_bmrs_fuelinst_interconnector_flow_5min_i16"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
WEEK_DIR="$DOWNLOAD_DIR/weeks"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
TOOL="$RECIPE_DIR/scripts/fuelinst.py"
API="https://data.elexon.co.uk/bmrs/api/v1/datasets/FUELINST"
FUELS="fuelType=INTFR&fuelType=INTIFA2&fuelType=INTELEC&fuelType=INTNED&fuelType=INTNEM&fuelType=INTNSL&fuelType=INTVKL&fuelType=INTIRL&fuelType=INTEW&fuelType=INTGRNL"
UA="openzl-public-datasets-elexon-fuelinst/1.0"

mkdir -p "$WEEK_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

# Licence page (small HTML, kept as evidence; must still carry the attribution text).
lic="$DOWNLOAD_DIR/licence.html"
curl --fail --silent --show-error --location --retry 5 --retry-delay 5 --max-time 120 \
  --max-filesize 5000000 --user-agent "$UA" --output "$lic.part" \
  "https://www.elexon.co.uk/bsc/data/balancing-mechanism-reporting-agent/copyright-licence-bmrs-data/"
if ! grep -q "Contains BMRS data" "$lic.part"; then
  echo "FATAL: licence page no longer contains the BMRS attribution statement" >&2
  exit 1
fi
mv "$lic.part" "$lic"

n=0
fetched=0
empty=0
while IFS=$'\t' read -r -u 3 start end name; do
  [ -n "$start" ] || continue
  n=$((n + 1))
  final="$WEEK_DIR/$name"
  if [ -f "$final" ]; then
    if python3 -I "$TOOL" validate --file "$final" --start "$start" --end "$end" > /dev/null; then
      continue
    fi
    echo "cached $name failed validation; re-fetching"
    rm -f "$final"
  fi
  url="$API?publishDateTimeFrom=$start&publishDateTimeTo=$end&$FUELS&format=csv"
  part="$final.part"
  rm -f "$part"
  ok=0
  for attempt in 1 2 3 4 5; do
    if curl --fail --silent --show-error --location --retry 8 --retry-delay 5 --retry-connrefused \
        --max-time 300 --max-filesize 50000000 --user-agent "$UA" --output "$part" "$url"; then
      ok=1
      break
    fi
    echo "curl failed window=$start attempt=$attempt; sleeping"
    sleep $((attempt * 10))
  done
  if [ "$ok" -ne 1 ]; then
    echo "FATAL: could not fetch $url" >&2
    exit 1
  fi
  if ! out="$(python3 -I "$TOOL" validate --file "$part" --start "$start" --end "$end")"; then
    echo "$out"
    mv -f "$part" "$final.rejected"
    echo "FATAL: $name failed validation; body kept as $final.rejected" >&2
    exit 1
  fi
  echo "[$n/470] $out"
  case "$out" in *EMPTY_WINDOW*) empty=$((empty + 1)) ;; esac
  mv "$part" "$final"
  fetched=$((fetched + 1))
  sleep 0.3
done 3< <(python3 -I "$TOOL" windows)

total_empty=0
for f in "$WEEK_DIR"/fuelinst_int_*.csv; do
  if [ "$(wc -l < "$f")" -le 1 ]; then total_empty=$((total_empty + 1)); fi
done
echo "windows=$n fetched_this_run=$fetched empty_this_run=$empty empty_total=$total_empty"
if [ "$total_empty" -gt 5 ]; then
  echo "FATAL: $total_empty header-only windows (limit 5)" >&2
  exit 1
fi
count="$(ls "$WEEK_DIR"/fuelinst_int_*.csv | wc -l)"
if [ "$count" -ne 470 ]; then
  echo "FATAL: expected 470 window files, found $count" >&2
  exit 1
fi
( cd "$WEEK_DIR" && sha256sum fuelinst_int_*.csv > ../SHA256SUMS )
du -cb "$WEEK_DIR"/fuelinst_int_*.csv | tail -1
echo "[$(date -Is)] download done dataset=$DATASET_ID"
