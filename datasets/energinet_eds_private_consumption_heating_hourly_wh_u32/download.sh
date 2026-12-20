#!/usr/bin/env bash
# Download 48 monthly CSV exports (UTC months 2021-01 .. 2024-12) of the
# Energi Data Service dataset PrivateConsumptionHeatingHour, projected to the
# four key columns plus ConsumptionkWh and explicitly sorted.
#
# The API ignores HTTP Range (it always answers 200 with the whole body), so
# each month is fetched whole into a fresh .part file; curl fails on a body
# shorter than Content-Length. Each file is validated semantically
# (scripts/eds_month.py) and, when months.tsv carries a sha256 for the month,
# must match it byte-exactly. Observed bytes/sha256 are written to
# $DATA_DIR/logs/<id>/observed_sources.tsv.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="energinet_eds_private_consumption_heating_hourly_wh_u32"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
MONTHS="$RECIPE_DIR/months.tsv"
VALIDATOR="$RECIPE_DIR/scripts/eds_month.py"
UA="openzl-public-datasets-eds/1.0"
BASE="https://api.energidataservice.dk/dataset/PrivateConsumptionHeatingHour/download"
COLUMNS="TimeUTC,MunicipalityCode,HousingCategory,HeatingCategory,ConsumptionkWh"
SORT="TimeUTC%20asc,MunicipalityCode%20asc,HousingCategory%20asc,HeatingCategory%20asc"

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

# Liveness: dataset metadata endpoint must answer JSON naming the dataset.
meta="$(curl -fsSL --max-time 60 --retry 5 --retry-delay 5 --retry-all-errors \
  --user-agent "$UA" "https://api.energidataservice.dk/meta/dataset/PrivateConsumptionHeatingHour")"
if ! grep -q '"datasetName":"PrivateConsumptionHeatingHour"' <<<"$meta"; then
  echo "FATAL: metadata endpoint did not describe PrivateConsumptionHeatingHour" >&2
  exit 1
fi

OBSERVED="$LOG_DIR/observed_sources.tsv"
printf 'month\tbytes\tsha256\tvalidation\n' > "$OBSERVED.tmp"

check() {  # file month pinned_sha -> prints validator line, non-zero on failure
  local file="$1" month="$2" pin="$3" line sha
  line="$(python3 -I -B "$VALIDATOR" "$file" "${month:0:4}" "$((10#${month:5:2}))")" || return 1
  sha="$(sed -n 's/.* sha256=\([0-9a-f]*\).*/\1/p' <<<"$line")"
  if [ -n "$pin" ] && [ "$sha" != "$pin" ]; then
    echo "sha256 mismatch for $month: got $sha pinned $pin" >&2
    return 1
  fi
  echo "$line"
}

total=0
count=0
while IFS=$'\t' read -r month start end pin; do
  [ "$month" = "month" ] && continue
  [ -n "$month" ] || continue
  out="$DOWNLOAD_DIR/$month.csv"
  if [ -s "$out" ] && [ "${FORCE_DOWNLOAD:-0}" != "1" ]; then
    if line="$(check "$out" "$month" "$pin")"; then
      echo "cache_hit $line"
    else
      echo "cached $month failed validation; re-downloading"
      rm -f "$out"
    fi
  fi
  if [ ! -s "$out" ]; then
    url="$BASE?format=csv&start=$start&end=$end&timezone=UTC&columns=$COLUMNS&sort=$SORT"
    echo "[$(date -Is)] fetching $month $url"
    ok=0
    for attempt in 1 2 3; do
      rm -f "$out.part"
      if curl -fsSL --retry 10 --retry-delay 5 --retry-all-errors \
          --speed-limit 1024 --speed-time 120 --max-filesize 200000000 \
          --user-agent "$UA" --output "$out.part" "$url" \
        && line="$(check "$out.part" "$month" "$pin")"; then
        ok=1
        break
      fi
      echo "attempt $attempt for $month failed; retrying in 30 s"
      sleep 30
    done
    if [ "$ok" != 1 ]; then
      echo "FATAL: $month could not be fetched and validated" >&2
      exit 1
    fi
    mv "$out.part" "$out"
    echo "downloaded $line"
  fi
  bytes="$(sed -n 's/.* bytes=\([0-9]*\).*/\1/p' <<<"$line")"
  sha="$(sed -n 's/.* sha256=\([0-9a-f]*\).*/\1/p' <<<"$line")"
  printf '%s\t%s\t%s\t%s\n' "$month" "$bytes" "$sha" "$line" >> "$OBSERVED.tmp"
  total=$((total + bytes))
  count=$((count + 1))
done < "$MONTHS"

expected="$(tail -n +2 "$MONTHS" | grep -c .)"
if [ "$count" != "$expected" ]; then
  echo "FATAL: validated $count of $expected months" >&2
  exit 1
fi
mv "$OBSERVED.tmp" "$OBSERVED"
echo "months=$count total_bytes=$total observed=$OBSERVED"
echo "[$(date -Is)] download done dataset=$DATASET_ID"
