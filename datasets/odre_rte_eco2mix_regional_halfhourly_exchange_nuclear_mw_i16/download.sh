#!/usr/bin/env bash
# Download the ODRE / RTE eCO2mix regional consolidated/definitive balance
# (eco2mix-regional-cons-def) as projected CSV exports, one file per
# administrative region x local calendar year (12 regions x 2013-2025 = 156
# files, ~1.35 MB each), and validate every file (BOM, header, 48 unique local
# slots per day, nature 'Données définitives', integer MW cells).
#
# The ODS export endpoint streams generated content and ignores Range headers,
# so the transfer is split into small per-region-year slices instead of
# relying on curl -C -. A validated file is never fetched again.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="odre_rte_eco2mix_regional_halfhourly_exchange_nuclear_mw_i16"
ODS="eco2mix-regional-cons-def"
API="https://odre.opendatasoft.com/api/explore/v2.1/catalog/datasets"
SELECT="date_heure,date,heure,nature,nucleaire,ech_physiques"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
UA="openzl-public-datasets-odre-eco2mix/1.0"
PY="$RECIPE_DIR/scripts/eco2mix.py"

mkdir -p "$DOWNLOAD_DIR/meta" "$DOWNLOAD_DIR/csv" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

# 1. Dataset metadata: license, publisher, record count and schema.
meta="$DOWNLOAD_DIR/meta/$ODS.json"
curl --fail --silent --show-error --location \
  --retry 5 --retry-delay 3 --retry-all-errors --max-time 180 --max-filesize 5000000 \
  --user-agent "$UA" --output "$meta.part" "$API/$ODS"
mv "$meta.part" "$meta"
python3 -I "$PY" validate-meta --path "$meta"

# 2. Per region x local-year projected CSV exports.
# Local year Y (Europe/Paris) = date_heure in [Y-1-12-31T23:00Z, Y-12-31T23:00Z),
# since 1 January is always CET (UTC+1).
fetched=0
cached=0
while read -r region year lo hi expected; do
  out="$DOWNLOAD_DIR/csv/${region}_${year}.csv"
  if [ -s "$out" ] && [ "${FORCE_DOWNLOAD:-0}" != "1" ]; then
    if python3 -I "$PY" validate-file --path "$out" --year "$year" >/dev/null; then
      cached=$((cached + 1))
      continue
    fi
    echo "cached file failed validation, refetching: $out"
  fi
  where="code_insee_region=\"$region\" and date_heure >= date'$lo' and date_heure < date'$hi'"
  ok=0
  for attempt in 1 2 3 4 5; do
    rm -f "$out.part"
    echo "fetch region=$region year=$year attempt=$attempt expected_rows=$expected"
    if curl --fail --silent --show-error --location --compressed \
        --retry 10 --retry-delay 5 --retry-all-errors \
        --speed-limit 1024 --speed-time 120 \
        --user-agent "$UA" --output "$out.part" \
        --get "$API/$ODS/exports/csv" \
        --data-urlencode "select=$SELECT" \
        --data-urlencode "where=$where" \
        --data-urlencode "delimiter=;" \
      && python3 -I "$PY" validate-file --path "$out.part" --year "$year"; then
      mv "$out.part" "$out"
      ok=1
      break
    fi
    sleep $((attempt * 10))
  done
  if [ "$ok" != "1" ]; then
    echo "FATAL: could not fetch a valid export for region $region year $year" >&2
    exit 1
  fi
  fetched=$((fetched + 1))
done < <(python3 -I "$PY" list-requests)

total_bytes="$(du -sb "$DOWNLOAD_DIR" | cut -f1)"
echo "files_fetched=$fetched files_cached=$cached download_bytes=$total_bytes"
( cd "$DOWNLOAD_DIR" && find . -name '*.csv' -type f | sort | xargs sha256sum ) > "$LOG_DIR/download_sha256.txt"
echo "sha256 inventory written to $LOG_DIR/download_sha256.txt"
echo "[$(date -Is)] download done dataset=$DATASET_ID"
