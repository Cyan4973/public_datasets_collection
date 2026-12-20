#!/usr/bin/env bash
# Download the 311 complete WA FuelWatch monthly retail price CSVs
# (FuelWatchRetail-01-2001.csv .. FuelWatchRetail-11-2026.csv) pinned in
# sources.tsv, plus the list API JSON and the data.wa.gov.au CKAN package
# record (licence evidence).
#
# - The live list API is re-fetched first; every pinned file must still be
#   listed with the same byte size and blob URL, otherwise the run aborts.
#   The live current-month file (12-2026) is not pinned and not fetched.
# - Each CSV is fetched resumably (curl -C -, stall-based abort, no --max-time)
#   into <file>.part, then checked: exact pinned size, header starting with
#   PUBLISH_DATE and containing the required columns, >= 10,000 rows, >= 99% of
#   ULP prices parse on the 0.1 c/L lattice, dominant PUBLISH_DATE month equal to
#   the file month.  Only then is it renamed.  A failed check keeps the body as
#   <file>.rejected and exits non-zero.
# - Re-runs skip files that already validate.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in
  /*) DATA_ROOT="$DATA_DIR" ;;
  *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;;
esac
DATASET_ID="wa_fuelwatch_station_daily_ulp_price_u16"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
MONTH_DIR="$DOWNLOAD_DIR/monthly"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
TOOL="$RECIPE_DIR/scripts/fuelwatch.py"
SOURCES="$RECIPE_DIR/sources.tsv"
LIST_API="https://www.fuelwatch.wa.gov.au/api/report/monthly-retail-prices"
CKAN="https://catalogue.data.wa.gov.au/api/3/action/package_show?id=fuelwatch-historic-fuel-prices"
BLOB="https://warsydprdstafuelwatch.blob.core.windows.net/historical-reports"
UA="openzl-public-datasets-wa-fuelwatch/1.0"

mkdir -p "$MONTH_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

# 1. Licence evidence: CKAN package record must still say cc-by.
curl --fail --silent --show-error --location --retry 5 --retry-delay 5 --max-time 120 \
  --max-filesize 5000000 --user-agent "$UA" --output "$DOWNLOAD_DIR/ckan_package.json.part" "$CKAN"
python3 -I - "$DOWNLOAD_DIR/ckan_package.json.part" <<'PY'
import json, sys
d = json.load(open(sys.argv[1]))
r = d["result"]
assert d.get("success") is True, "CKAN success flag false"
assert r.get("license_id") == "cc-by", "licence changed: %r" % r.get("license_id")
print("licence ok:", r.get("license_id"), "|", r.get("license_title"))
PY
mv "$DOWNLOAD_DIR/ckan_package.json.part" "$DOWNLOAD_DIR/ckan_package.json"

# 2. Re-validate the pinned list against the live list API.
curl --fail --silent --show-error --location --retry 5 --retry-delay 5 --max-time 120 \
  --max-filesize 5000000 --user-agent "$UA" --output "$DOWNLOAD_DIR/monthly_retail_prices.json.part" "$LIST_API"
if ! python3 -I "$TOOL" check-list --list "$DOWNLOAD_DIR/monthly_retail_prices.json.part" --sources "$SOURCES"; then
  echo "FATAL: live list API no longer matches pinned sources.tsv" >&2
  exit 1
fi
mv "$DOWNLOAD_DIR/monthly_retail_prices.json.part" "$DOWNLOAD_DIR/monthly_retail_prices.json"

# 3. Monthly CSVs.
n=0
fetched=0
while IFS=$'\t' read -r -u 3 year month name bytes; do
  [ "$year" = "year" ] && continue
  [ -n "$name" ] || continue
  n=$((n + 1))
  final="$MONTH_DIR/$name"
  if [ -f "$final" ]; then
    if python3 -I "$TOOL" validate --file "$final" --bytes "$bytes" --year "$year" --month "$((10#$month))" > /dev/null; then
      continue
    fi
    echo "cached $name failed validation; re-fetching"
    rm -f "$final"
  fi
  part="$final.part"
  if [ -f "$part" ] && [ "$(stat -c %s "$part")" -gt "$bytes" ]; then
    rm -f "$part"
  fi
  ok=0
  for attempt in 1 2 3 4 5; do
    if curl --fail --silent --show-error --location -C - --retry 10 --retry-delay 5 --retry-connrefused \
        --speed-limit 1024 --speed-time 120 --user-agent "$UA" --output "$part" "$BLOB/$name"; then
      ok=1
      break
    fi
    echo "curl failed $name attempt=$attempt; sleeping"
    sleep $((attempt * 10))
  done
  if [ "$ok" -ne 1 ]; then
    echo "FATAL: could not fetch $BLOB/$name" >&2
    exit 1
  fi
  if ! out="$(python3 -I "$TOOL" validate --file "$part" --bytes "$bytes" --year "$year" --month "$((10#$month))")"; then
    echo "$out"
    mv -f "$part" "$final.rejected"
    echo "FATAL: $name failed validation; body kept as $final.rejected" >&2
    exit 1
  fi
  echo "[$n/311] $out"
  mv "$part" "$final"
  fetched=$((fetched + 1))
done 3< "$SOURCES"

count="$(ls "$MONTH_DIR"/FuelWatchRetail-*.csv | wc -l)"
if [ "$count" -ne 311 ] || [ "$n" -ne 311 ]; then
  echo "FATAL: expected 311 monthly files, found $count (listed $n)" >&2
  exit 1
fi
( cd "$MONTH_DIR" && sha256sum FuelWatchRetail-*.csv > ../SHA256SUMS )
echo "files=$count fetched_this_run=$fetched total_bytes=$(du -cb "$MONTH_DIR"/FuelWatchRetail-*.csv | tail -1 | cut -f1)"
echo "[$(date -Is)] download done dataset=$DATASET_ID"
