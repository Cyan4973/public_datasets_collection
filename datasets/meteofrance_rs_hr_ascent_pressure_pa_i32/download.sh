#!/usr/bin/env bash
# Fetch the 4,287 pinned Météo-France HR_complet radiosonde CSVs listed in
# sources.tsv from the anonymous OVH S3 bucket, then validate size, MD5 (the
# single-part S3 ETag) and the CSV header of every file. Re-runs skip files
# that already validate; corrupt or partial files are deleted and refetched.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
DATASET_ID="meteofrance_rs_hr_ascent_pressure_pa_i32"
DOWNLOAD_DIR="$REPO_ROOT/$DATA_DIR/downloads/$DATASET_ID"
CSV_DIR="$DOWNLOAD_DIR/csv"
LOG_DIR="$REPO_ROOT/$DATA_DIR/logs/$DATASET_ID"
BUCKET="https://meteofrance.s3.sbg.io.cloud.ovh.net"
UA="openzl-public-datasets-meteofrance-rs-download/1.0"
EXPECTED_FILES=4287
EXPECTED_BYTES=1360721684

mkdir -p "$CSV_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

nrows=$(($(wc -l < "$RECIPE_DIR/sources.tsv") - 1))
[[ "$nrows" = "$EXPECTED_FILES" ]] || { echo "sources.tsv has $nrows rows, expected $EXPECTED_FILES" >&2; exit 1; }
sum_bytes=$(awk -F'\t' 'NR>1{s+=$3} END{printf "%d", s}' "$RECIPE_DIR/sources.tsv")
[[ "$sum_bytes" = "$EXPECTED_BYTES" ]] || { echo "sources.tsv bytes $sum_bytes, expected $EXPECTED_BYTES" >&2; exit 1; }

# Liveness check on the first pinned object (one-byte range GET).
first_key=$(awk -F'\t' 'NR==2{print $1}' "$RECIPE_DIR/sources.tsv")
curl --globoff --fail --silent --show-error --location --max-time 60 \
  --range 0-0 --output /dev/null --user-agent "$UA" "$BUCKET/$first_key"

MISSING="$DOWNLOAD_DIR/missing.txt"
CONFIG="$DOWNLOAD_DIR/curl_batch.cfg"
for pass in 1 2 3 4 5; do
  python3 -I "$RECIPE_DIR/scripts/rs_hr.py" check --sources "$RECIPE_DIR/sources.tsv" \
    --download-dir "$CSV_DIR" --missing-out "$MISSING"
  nmiss=$(wc -l < "$MISSING")
  [[ "$nmiss" -gt 0 ]] || break
  echo "pass=$pass fetching $nmiss files"
  awk -F'\t' -v bucket="$BUCKET" -v dir="$CSV_DIR" '
    NR==FNR { want[$1]=1; next }
    FNR>1 && ($2 in want) { printf "url = \"%s/%s\"\noutput = \"%s/%s\"\n", bucket, $1, dir, $2 }
  ' "$MISSING" "$RECIPE_DIR/sources.tsv" > "$CONFIG"
  curl --globoff --fail --silent --show-error --location \
    --parallel --parallel-max 8 \
    --retry 5 --retry-delay 3 --retry-all-errors \
    --connect-timeout 30 --max-time 600 --speed-limit 1024 --speed-time 120 \
    --max-filesize 20000000 --user-agent "$UA" --config "$CONFIG" \
    || echo "curl batch pass=$pass returned non-zero; re-validating"
done

python3 -I "$RECIPE_DIR/scripts/rs_hr.py" check --sources "$RECIPE_DIR/sources.tsv" \
  --download-dir "$CSV_DIR" --missing-out "$MISSING"
nmiss=$(wc -l < "$MISSING")
[[ "$nmiss" = 0 ]] || { echo "$nmiss files still missing or invalid after retries" >&2; exit 1; }
actual=$(find "$CSV_DIR" -maxdepth 1 -name '*.HR_complet.csv' -printf '%s\n' | awk '{s+=$1} END{printf "%d", s}')
[[ "$actual" = "$EXPECTED_BYTES" ]] || { echo "local bytes $actual, expected $EXPECTED_BYTES (stray files?)" >&2; exit 1; }
rm -f "$CONFIG"
echo "[$(date -Is)] download done dataset=$DATASET_ID files=$EXPECTED_FILES bytes=$actual"
