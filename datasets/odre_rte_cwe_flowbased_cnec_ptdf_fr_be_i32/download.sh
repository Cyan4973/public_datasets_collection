#!/usr/bin/env bash
# Download the two frozen ODRE / RTE CWE flow-based monitoring datasets
# (2020 and 2021-2022) as six-column projected CSV exports, one file per UTC
# month, and validate every file against the pinned per-month row count.
#
# The ODS export endpoint streams generated content and ignores Range headers,
# so the transfer is split into 32 monthly slices (~2-8 MB each) instead of
# relying on curl -C -. A validated month is never fetched again.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="odre_rte_cwe_flowbased_cnec_ptdf_fr_be_i32"
API="https://odre.opendatasoft.com/api/explore/v2.1/catalog/datasets"
SELECT="pas_de_temps_concerne_mtu,nom_de_la_cnec,code_eic_de_la_cne,code_eic_de_la_contingence,echeance,ptdf_fr_be"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
UA="openzl-public-datasets-odre-cwe-ptdf/1.0"
PY="$RECIPE_DIR/scripts/odre_ptdf.py"

mkdir -p "$DOWNLOAD_DIR/meta" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

# 1. Dataset metadata: license, publisher, record count and schema.
for ds in monitoring-capacites-echanges-cwe monitoring-capacites-echanges-cwe-2021-2022; do
  meta="$DOWNLOAD_DIR/meta/$ds.json"
  curl --fail --silent --show-error --location \
    --retry 5 --retry-delay 3 --retry-all-errors --max-time 180 --max-filesize 5000000 \
    --user-agent "$UA" --output "$meta.part" "$API/$ds"
  mv "$meta.part" "$meta"
  python3 -I "$PY" validate-meta --path "$meta" --dataset "$ds"
done

# 2. Monthly projected CSV exports.
fetched=0
cached=0
while read -r ds month expected; do
  out="$DOWNLOAD_DIR/$ds/$month.csv"
  mkdir -p "$DOWNLOAD_DIR/$ds"
  if [ -s "$out" ] && [ "${FORCE_DOWNLOAD:-0}" != "1" ]; then
    if python3 -I "$PY" validate-file --path "$out" --month "$month" --expected-rows "$expected" >/dev/null; then
      cached=$((cached + 1))
      continue
    fi
    echo "cached file failed validation, refetching: $out"
  fi
  next="$(date -u -d "$month-01 +1 month" +%Y-%m)"
  where="pas_de_temps_concerne_mtu >= date'$month-01' and pas_de_temps_concerne_mtu < date'$next-01'"
  ok=0
  for attempt in 1 2 3 4 5; do
    rm -f "$out.part"
    echo "fetch dataset=$ds month=$month attempt=$attempt expected_rows=$expected"
    if curl --fail --silent --show-error --location --compressed \
        --retry 10 --retry-delay 5 --retry-all-errors \
        --speed-limit 1024 --speed-time 120 \
        --user-agent "$UA" --output "$out.part" \
        --get "$API/$ds/exports/csv" \
        --data-urlencode "select=$SELECT" \
        --data-urlencode "where=$where" \
        --data-urlencode "delimiter=;" \
      && python3 -I "$PY" validate-file --path "$out.part" --month "$month" --expected-rows "$expected"; then
      mv "$out.part" "$out"
      ok=1
      break
    fi
    sleep $((attempt * 10))
  done
  if [ "$ok" != "1" ]; then
    echo "FATAL: could not fetch a valid export for $ds $month" >&2
    exit 1
  fi
  fetched=$((fetched + 1))
done < <(python3 -I "$PY" list-months)

total_bytes="$(du -sb "$DOWNLOAD_DIR" | cut -f1)"
echo "months_fetched=$fetched months_cached=$cached download_bytes=$total_bytes"
( cd "$DOWNLOAD_DIR" && find . -name '*.csv' -type f | sort | xargs sha256sum ) > "$LOG_DIR/download_sha256.txt"
echo "sha256 inventory written to $LOG_DIR/download_sha256.txt"
echo "[$(date -Is)] download done dataset=$DATASET_ID"
