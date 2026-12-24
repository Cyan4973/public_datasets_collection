#!/usr/bin/env bash
# Download the 155 pinned Mars 2020 MEDA Radiation and Dust Sensor raw EDR
# tables (WE__<sol>___________ESD_RDS_________________J<nn>.CSV, PDS4 bundle
# urn:nasa:pds:mars2020_meda, collection data_raw_env) from the NASA PDS
# Atmospheres Node.  Anonymous HTTPS only; 3,069,264,475 bytes total.
# Resumable .part files (curl -C -, stall-based abort), promoted only at the
# pinned label byte size; then every file must match its PDS4-label MD5 and
# pass a full semantic parse (1937-byte header with the 98 RDS field names,
# CRLF records, label record count, 98 fields per record, cumulate number an
# unsigned integer or empty, RDS_TOP_SE_1_ACCUM an unsigned decimal integer
# <= 2^32-1 or empty).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in
  /*) DATA_ROOT="$DATA_DIR" ;;
  *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;;
esac
DATASET_ID="nasa_pds_m2020_meda_rds_top_photodiode1_accum_counts_u32"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
INVENTORY="$RECIPE_DIR/files.tsv"
PY="$RECIPE_DIR/scripts/meda_rds.py"
BASE_URL="https://atmos.nmsu.edu/PDS/data/PDS4/Mars2020/mars2020_meda/data_raw_env"
UA="openzl-public-datasets-m2020-meda-rds/1.0"
MAX_PASSES=8

mkdir -p "$DOWNLOAD_DIR/csv" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

python3 "$RECIPE_DIR/scripts/selftest_meda_rds.py"

# Liveness: one-byte range GET of the first pinned file must return 'S' (SCLK header).
read -r first_range first_sol first_file < <(awk -F'\t' 'NR==2 {print $1, $2, $3}' "$INVENTORY")
probe="$(curl --fail --silent --show-error --location --max-time 60 --retry 3 \
  --user-agent "$UA" --range 0-0 "$BASE_URL/$first_range/$first_sol/$first_file")"
if [ "$probe" != "S" ]; then
  echo "FATAL: liveness probe did not return the CSV header byte (got '$probe')" >&2
  exit 1
fi
echo "liveness ok ($first_file)"

CONFIG="$DOWNLOAD_DIR/curl_csv.cfg"
for pass in $(seq 1 "$MAX_PASSES"); do
  python3 "$PY" plan --inventory "$INVENTORY" --downloads "$DOWNLOAD_DIR" --config "$CONFIG"
  pending="$(grep -c '^url = ' "$CONFIG" || true)"
  if [ "$pending" = "0" ]; then
    echo "all files complete after pass=$pass"
    break
  fi
  echo "[$(date -Is)] pass=$pass fetching=$pending"
  curl --fail --silent --show-error --location \
    --retry 10 --retry-delay 5 --retry-all-errors \
    --connect-timeout 30 --speed-limit 1024 --speed-time 120 \
    --continue-at - --parallel --parallel-max 4 \
    --user-agent "$UA" --config "$CONFIG" || echo "curl reported failures on pass=$pass; revalidating"
done
python3 "$PY" plan --inventory "$INVENTORY" --downloads "$DOWNLOAD_DIR" --config "$CONFIG"
if [ "$(grep -c '^url = ' "$CONFIG" || true)" != "0" ]; then
  echo "FATAL: downloads still incomplete after $MAX_PASSES passes" >&2
  exit 1
fi
rm -f "$CONFIG"

python3 "$PY" check-downloads --inventory "$INVENTORY" --downloads "$DOWNLOAD_DIR"
echo "total_bytes=$(du -sb "$DOWNLOAD_DIR/csv" | cut -f1)"
echo "[$(date -Is)] download done dataset=$DATASET_ID"
