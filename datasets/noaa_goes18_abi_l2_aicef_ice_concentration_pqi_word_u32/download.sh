#!/usr/bin/env bash
# Download the 8 pinned GOES-18 ABI L2 AICEF (Cryosphere Ice Concentration and
# Extent, full disk, 2 km) NetCDF4 files: calendar year 2025, days of year
# 001, 046, 091, 136, 181, 226, 271 and 316, the first Mode-6 full-disk scan of
# hour 18 UTC. Source: the public NOAA Open Data Dissemination S3 bucket
# noaa-goes18, anonymous HTTPS only. Every file must match the size and MD5
# (single-part S3 ETag) pinned in scripts/inventory.tsv, whose SHA-256 is
# pinned in scripts/aicef_pqi.py, carry the HDF5 signature, and decode to a
# valid 5424x5424 uint32 PQI grid with the pinned attributes, filters and
# chunking. Whole files (5.9-7.0 MB each, 50,954,441 bytes in total) are
# fetched; a SHA-256 ledger of the accepted files is written next to them.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in
  /*) DATA_ROOT="$DATA_DIR" ;;
  *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;;
esac
DATASET_ID="noaa_goes18_abi_l2_aicef_ice_concentration_pqi_word_u32"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
BASE_URL="https://noaa-goes18.s3.amazonaws.com"
MAX_PASSES=6
UA="openzl-public-datasets-noaa-goes18-aicef-pqi/1.0"
PY="$RECIPE_DIR/scripts/aicef_pqi.py"

mkdir -p "$DOWNLOAD_DIR/nc" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

python3 "$PY" selftest

# Liveness: one-byte range GET of the first pinned object.
first_key="$(awk -F'\t' 'NR==2 {print $3}' "$RECIPE_DIR/scripts/inventory.tsv")"
code="$(curl -sS -L -o /dev/null -w '%{http_code}' -r 0-0 --retry 5 --retry-delay 5 \
  --connect-timeout 30 --max-time 120 --user-agent "$UA" "$BASE_URL/$first_key" || true)"
if [ "$code" != "206" ] && [ "$code" != "200" ]; then
  echo "FATAL: liveness probe of $BASE_URL/$first_key returned HTTP $code" >&2
  exit 1
fi

CONFIG="$DOWNLOAD_DIR/curl_nc.cfg"
done_ok=0
for pass in $(seq 1 "$MAX_PASSES"); do
  python3 "$PY" plan --downloads "$DOWNLOAD_DIR" --base-url "$BASE_URL" --config "$CONFIG"
  pending="$(grep -c '^url = ' "$CONFIG" || true)"
  if [ "$pending" = "0" ]; then
    echo "all files present and valid after pass=$pass"
    done_ok=1
    break
  fi
  echo "[$(date -Is)] pass=$pass fetching=$pending"
  curl --fail --silent --show-error --location \
    --retry 10 --retry-delay 5 --retry-all-errors \
    --connect-timeout 30 --speed-limit 1024 --speed-time 120 \
    --continue-at - --parallel --parallel-max 8 \
    --user-agent "$UA" --config "$CONFIG" || echo "curl reported failures on pass=$pass; revalidating"
done
if [ "$done_ok" != "1" ]; then
  python3 "$PY" plan --downloads "$DOWNLOAD_DIR" --base-url "$BASE_URL" --config "$CONFIG"
  if [ "$(grep -c '^url = ' "$CONFIG" || true)" != "0" ]; then
    echo "FATAL: still incomplete after $MAX_PASSES passes" >&2
    exit 1
  fi
fi
rm -f "$CONFIG"

# Semantic check: every file decodes (HDF5 checksums, PQI shape/dtype/filters/
# chunking/fill message, attributes) to a valid PQI grid; producer identity and
# algorithm version are printed as a census (enforced by build/verify).
python3 "$PY" check-downloads --downloads "$DOWNLOAD_DIR"

( cd "$DOWNLOAD_DIR/nc" && sha256sum -- *.nc ) > "$DOWNLOAD_DIR/sha256sums.txt"
echo "sha256 ledger: $DOWNLOAD_DIR/sha256sums.txt ($(wc -l < "$DOWNLOAD_DIR/sha256sums.txt") files)"

echo "[$(date -Is)] download done dataset=$DATASET_ID"
