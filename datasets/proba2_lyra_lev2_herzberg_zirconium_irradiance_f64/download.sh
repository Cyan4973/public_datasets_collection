#!/usr/bin/env bash
# Download the 28 pinned PROBA2/LYRA Level-2 standard daily FITS files
# (lyra_YYYYMMDD-000000_lev2_std.fits, the 15th of every 7th month
# 2011-01..2026-10, one fallback day) from the ROB PROBA2 Science Center,
# anonymously.  2,161,756,800 bytes total.
#
# Files are fetched serially into resumable .part files (curl -C -, stall-based
# limits, no --max-time), promoted only at the pinned byte size (and pinned
# SHA-256 where files.tsv lists one), then every file is fully validated as a
# semantic check: FITS structure with the header end derived from END cards,
# LYRA / LEVEL 2 / OBS_MODE standard / ALGOR_V 'EDG=2.1  BSDG=1.0' identity,
# BINTABLE 'IRRAD LEVEL 2' with NAXIS1 45 and the exact TTYPE/TFORM/TUNIT
# layout, NAXIS2 = pinned row count, exact file length, TIME on the 50 ms
# lattice.  Observed SHA-256 of every file is written to observed_sha256.tsv.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in
  /*) DATA_ROOT="$DATA_DIR" ;;
  *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;;
esac
DATASET_ID="proba2_lyra_lev2_herzberg_zirconium_irradiance_f64"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
INVENTORY="$RECIPE_DIR/files.tsv"
PY="$RECIPE_DIR/scripts/lyra.py"
BASE_URL="https://proba2.sidc.be/lyra/data/bsd"
UA="openzl-public-datasets-proba2-lyra/1.0"
MAX_PASSES=6

mkdir -p "$DOWNLOAD_DIR/daily" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

python3 -I "$RECIPE_DIR/scripts/selftest_lyra.py"

# Liveness: a one-byte range GET of the first pinned file must return 'S'
# (start of the FITS 'SIMPLE' card).
first_date="$(awk -F'\t' 'NR==2 {print $1}' "$INVENTORY")"
first_file="$(awk -F'\t' 'NR==2 {print $2}' "$INVENTORY")"
probe="$(curl --fail --silent --show-error --location --max-time 60 \
  --retry 8 --retry-delay 15 --user-agent "$UA" --range 0-0 \
  "$BASE_URL/${first_date//-//}/$first_file")"
if [ "$probe" != "S" ]; then
  echo "FATAL: liveness probe did not return the FITS 'S' byte (got '$probe')" >&2
  exit 1
fi
echo "liveness ok ($first_file)"

PENDING="$DOWNLOAD_DIR/pending.tsv"
for pass in $(seq 1 "$MAX_PASSES"); do
  python3 -I "$PY" plan --inventory "$INVENTORY" --downloads "$DOWNLOAD_DIR" --pending "$PENDING"
  pending="$(wc -l < "$PENDING" | tr -d ' ')"
  if [ "$pending" = "0" ]; then
    echo "all files complete after pass=$pass"
    break
  fi
  echo "[$(date -Is)] pass=$pass fetching=$pending"
  while IFS=$'\t' read -r url part; do
    echo "[$(date -Is)] fetch $url"
    curl --fail --silent --show-error --location \
      --retry 10 --retry-delay 5 --retry-all-errors \
      --connect-timeout 30 --speed-limit 1024 --speed-time 120 \
      --continue-at - --user-agent "$UA" --output "$part" "$url" < /dev/null \
      || echo "curl failed for $url on pass=$pass; will revalidate"
    sleep 1
  done < "$PENDING"
done
python3 -I "$PY" plan --inventory "$INVENTORY" --downloads "$DOWNLOAD_DIR" --pending "$PENDING"
if [ "$(wc -l < "$PENDING" | tr -d ' ')" != "0" ]; then
  echo "FATAL: downloads still incomplete after $MAX_PASSES passes" >&2
  exit 1
fi
rm -f "$PENDING"

python3 -I "$PY" check-downloads --inventory "$INVENTORY" --downloads "$DOWNLOAD_DIR"
echo "total_bytes=$(du -sb "$DOWNLOAD_DIR/daily" | cut -f1)"
echo "[$(date -Is)] download done dataset=$DATASET_ID"
