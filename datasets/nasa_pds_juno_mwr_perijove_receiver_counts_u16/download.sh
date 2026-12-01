#!/usr/bin/env bash
# Download the 68 pinned Juno MWR full-rate perijove EDR hours
# (MWRppDRyyyydddhh0000_R36000_V02.CSV + PDS3 .LBL, JNO-J-MWR-2-EDR-V2.0,
# PDS Atmospheres Node volume jnomwr_0100V2).  Anonymous HTTPS only.
# Resumable .part files are promoted only at the pinned byte size and the
# label MD5 (files.tsv); labels must match the pinned PRODUCT_ID/MD5/ROWS;
# every CSV is then fully parsed as a semantic check (147-field header,
# row count = label ROWS, integer receiver counts).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in
  /*) DATA_ROOT="$DATA_DIR" ;;
  *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;;
esac
DATASET_ID="nasa_pds_juno_mwr_perijove_receiver_counts_u16"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
INVENTORY="$RECIPE_DIR/files.tsv"
PY="$RECIPE_DIR/scripts/mwr_edr.py"
BASE_URL="https://atmos.nmsu.edu/PDS/data/jnomwr_0100V2/DATA/EDR"
UA="openzl-public-datasets-juno-mwr/1.0"
MAX_PASSES=8

mkdir -p "$DOWNLOAD_DIR/csv" "$DOWNLOAD_DIR/lbl" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

python3 "$RECIPE_DIR/scripts/selftest_mwr.py"

# Liveness: one-byte range GET of the first pinned CSV must return 't' (t_ephem_time header).
first_dir="$(awk -F'\t' 'NR==2 {print $1}' "$INVENTORY")"
first="$(awk -F'\t' 'NR==2 {print $2}' "$INVENTORY")"
probe="$(curl --fail --silent --show-error --location --max-time 60 --retry 3 \
  --user-agent "$UA" --range 0-0 "$BASE_URL/$first_dir/$first")"
if [ "$probe" != "t" ]; then
  echo "FATAL: liveness probe did not return the CSV header byte (got '$probe')" >&2
  exit 1
fi
echo "liveness ok ($first)"

CONFIG="$DOWNLOAD_DIR/curl_edr.cfg"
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
    --continue-at - --parallel --parallel-max 3 \
    --user-agent "$UA" --config "$CONFIG" || echo "curl reported failures on pass=$pass; revalidating"
done
python3 "$PY" plan --inventory "$INVENTORY" --downloads "$DOWNLOAD_DIR" --config "$CONFIG"
if [ "$(grep -c '^url = ' "$CONFIG" || true)" != "0" ]; then
  echo "FATAL: downloads still incomplete after $MAX_PASSES passes" >&2
  exit 1
fi
rm -f "$CONFIG"

python3 "$PY" check-downloads --inventory "$INVENTORY" --downloads "$DOWNLOAD_DIR"
echo "total_bytes=$(du -sb "$DOWNLOAD_DIR" | cut -f1)"
echo "[$(date -Is)] download done dataset=$DATASET_ID"
