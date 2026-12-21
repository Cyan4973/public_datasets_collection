#!/usr/bin/env bash
# Fetch, for each of the 522 pinned OSI-403 NH daily files in file_list.tsv
# (1st and 15th of every month, 2005-03..2026-11), two OPeNDAP responses from
# the met.no THREDDS server:
#   <file>.nc.das                      attribute text (~6 KB)
#   <file>.nc.dods?ice_type.ice_type   DAP2 binary subset of ice_type (851,392 B)
# then semantically validate every pair and record per-file sha256s.
# THREDDS DAP responses are generated on the fly (chunked, no Content-Length,
# no range support), so an incomplete or invalid response is deleted and
# re-fetched whole on the next pass.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in
  /*) DATA_ROOT="$DATA_DIR" ;;
  *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;;
esac
DATASET_ID="osisaf_osi403_nh_daily_sea_ice_type_class_i8"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
FILE_LIST="$RECIPE_DIR/file_list.tsv"
FILE_LIST_SHA256="1e94d678e52cc8909b80a4f9d3b4f46bf21138a467e0f51fa932d1449cf01d85"
PY="$RECIPE_DIR/scripts/osi403.py"
UA="openzl-public-datasets-osisaf-osi403/1.0"
MAX_PASSES=6

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

actual="$(sha256sum "$FILE_LIST" | cut -d' ' -f1)"
if [ "$actual" != "$FILE_LIST_SHA256" ]; then
  echo "FATAL: file_list.tsv sha256 $actual != pinned $FILE_LIST_SHA256" >&2
  exit 1
fi
python3 -I "$PY" selftest

config="$DOWNLOAD_DIR/curl.cfg"
for pass in $(seq 1 "$MAX_PASSES"); do
  python3 -I "$PY" plan --file-list "$FILE_LIST" --downloads "$DOWNLOAD_DIR" --config "$config"
  pending="$(grep -c '^url = ' "$config" || true)"
  if [ "$pending" = "0" ]; then
    echo "all responses present after pass=$pass"
    break
  fi
  echo "[$(date -Is)] pass=$pass fetching=$pending responses"
  # Polite: at most 3 concurrent requests against the live DAP server.
  curl --fail --silent --show-error --location --globoff \
    --retry 10 --retry-delay 5 --retry-all-errors \
    --connect-timeout 30 --speed-limit 1024 --speed-time 120 \
    --parallel --parallel-max 3 \
    --user-agent "$UA" --config "$config" || echo "curl reported failures on pass=$pass; revalidating"
  [ "$pass" -lt "$MAX_PASSES" ] && sleep 10
done
python3 -I "$PY" plan --file-list "$FILE_LIST" --downloads "$DOWNLOAD_DIR" --config "$config"
if [ "$(grep -c '^url = ' "$config" || true)" != "0" ]; then
  echo "FATAL: responses still missing or invalid after $MAX_PASSES passes" >&2
  exit 1
fi
rm -f "$config"

# Semantic check: every DAS must be OSI-403 NH with the pinned product/version,
# start_date equal to the file date, ice_type flag_values 1,2,3,4, _FillValue -1
# and the pinned projection; every DAP response must hold exactly one
# Byte ice_type[1][1120][760] array whose values are in {1,2,3,4,-1} and pass the
# non-degeneracy policy. Records downloads/<id>/sha256.tsv.
python3 -I "$PY" check-downloads --file-list "$FILE_LIST" --downloads "$DOWNLOAD_DIR"

echo "[$(date -Is)] download done dataset=$DATASET_ID"
