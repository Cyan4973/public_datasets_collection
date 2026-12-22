#!/usr/bin/env bash
# Fetch only the eICU-CRD Demo 2.0.1 checksum list, license and vitalPeriodic.csv.gz.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
DATASET_ID="physionet_eicu_demo_vitalperiodic_spo2_pct_u8"
BASE_URL="https://physionet.org/files/eicu-crd-demo/2.0.1"
DOWNLOAD_DIR="$REPO_ROOT/$DATA_DIR/downloads/$DATASET_ID"
LOG_DIR="$REPO_ROOT/$DATA_DIR/logs/$DATASET_ID"
UA="openzl-public-datasets-eicu-demo-download/1.0"

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

fetch_pinned() {  # fetch_pinned <url> <target> <size> <sha256>
  local url="$1" target="$2" size="$3" sha="$4"
  if [[ -s "$target" && "$(stat -c %s "$target")" = "$size" ]] \
    && [[ "$(sha256sum "$target" | awk '{print $1}')" = "$sha" ]]; then
    echo "cache_hit bytes=$size file=$(basename "$target")"
    return 0
  fi
  rm -f "$target"
  if [[ -f "$target.part" && "$(stat -c %s "$target.part")" -gt "$size" ]]; then
    rm -f "$target.part"
  fi
  echo "fetch bytes=$size url=$url"
  curl --globoff --fail --silent --show-error --location -C - \
    --retry 10 --retry-delay 5 --retry-all-errors \
    --connect-timeout 30 --speed-limit 1024 --speed-time 120 \
    --max-filesize $((size + 1024)) --user-agent "$UA" \
    --output "$target.part" "$url"
  local actual_size actual_sha
  actual_size="$(stat -c %s "$target.part")"
  actual_sha="$(sha256sum "$target.part" | awk '{print $1}')"
  if [[ "$actual_size" != "$size" || "$actual_sha" != "$sha" ]]; then
    echo "pin mismatch file=$(basename "$target") size=$actual_size sha256=$actual_sha (expected $size $sha)" >&2
    rm -f "$target.part"
    exit 1
  fi
  mv "$target.part" "$target"
}

fetch_pinned "$BASE_URL/SHA256SUMS.txt" "$DOWNLOAD_DIR/SHA256SUMS.txt" 2805 \
  eadde92e7e73248ce1c70e99fa8499c61c7239d6e7b32d1b4cf4746814870e21
fetch_pinned "$BASE_URL/LICENSE.txt" "$DOWNLOAD_DIR/LICENSE.txt" 25815 \
  bcdfcd4f31c790e30fb645dc36414907172405897adff329ad379eed85d12017

# Cross-check the pinned data checksum against the upstream checksum list.
want="04dc093a2e77cd4c52ac7f2a47a8356fbb7456c7f15deb20d5abb1ca4303231d"
grep -qx "$want vitalPeriodic.csv.gz" "$DOWNLOAD_DIR/SHA256SUMS.txt" \
  || { echo "SHA256SUMS.txt does not list the pinned vitalPeriodic.csv.gz digest" >&2; exit 1; }
grep -q "Open Database License (ODbL)" "$DOWNLOAD_DIR/LICENSE.txt" \
  || { echo "LICENSE.txt is not the ODbL text" >&2; exit 1; }

fetch_pinned "$BASE_URL/vitalPeriodic.csv.gz" "$DOWNLOAD_DIR/vitalPeriodic.csv.gz" 19391070 "$want"

# Semantic validation: gzip CRC, exact header, field counts, integer sao2 in 0..100.
python3 -I "$RECIPE_DIR/scripts/eicu_spo2.py" check-download --repo-root "$REPO_ROOT" --data-dir "$DATA_DIR"

echo "[$(date -Is)] download done dataset=$DATASET_ID"
