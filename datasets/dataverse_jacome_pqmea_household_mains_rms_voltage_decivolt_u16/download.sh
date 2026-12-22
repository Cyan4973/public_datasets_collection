#!/usr/bin/env bash
# Fetch "Voltage Data for Households" (Power Quality and Modern Energy for
# All study; Veronica Jacome, UC Berkeley), Harvard Dataverse
# doi:10.7910/DVN/MPT2OJ, version 2.0, CC0 1.0: the dataset JSON (license,
# version and file pins) and the single file householdvoltage.csv
# (265,990,142 bytes, Dataverse MD5 62325ed21f015342eca79138ca80de38).
#
# The access URL 303-redirects to a presigned (signed, short-lived) S3 URL,
# so every attempt starts again from api/access/datafile/3436718 and resumes
# the .part file with -C -. No hard --max-time; stall detection only.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="dataverse_jacome_pqmea_household_mains_rms_voltage_decivolt_u16"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
TOOL="$RECIPE_DIR/scripts/pqmea_voltage.py"
META_URL="https://dataverse.harvard.edu/api/datasets/:persistentId/?persistentId=doi:10.7910/DVN/MPT2OJ"
FILE_URL="https://dataverse.harvard.edu/api/access/datafile/3436718"
FILE_SIZE=265990142
# SHA-256 of householdvoltage.csv; recorded after the first verified fetch
# (Dataverse publishes only MD5). Empty = record only, non-empty = enforce.
PINNED_SHA256="2c25c616e709310d0080c2567fc1338dd48be3c7d1ba1838adee495902a481c1"
UA="openzl-public-datasets-pqmea-voltage/1.0"

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

python3 -I "$TOOL" selftest

# 1. Dataset metadata: version 2.0 RELEASED, CC0 1.0, one pinned file.
meta="$DOWNLOAD_DIR/dataset.json"
curl --fail --silent --show-error --location --retry 5 --retry-delay 5 --retry-all-errors \
  --max-time 300 --max-filesize 2000000 --user-agent "$UA" --output "$meta.part" "$META_URL"
mv "$meta.part" "$meta"
python3 -I "$TOOL" check-metadata "$meta"

# 2. householdvoltage.csv (resumable).
out="$DOWNLOAD_DIR/householdvoltage.csv"
if [ -f "$out" ] && [ "${FORCE_DOWNLOAD:-0}" != "1" ] && python3 -I "$TOOL" check-file "$out"; then
  echo "cached householdvoltage.csv"
else
  rm -f "$out"
  ok=0
  for attempt in 1 2 3 4 5 6; do
    have=0
    [ -f "$out.part" ] && have="$(stat -c %s "$out.part")"
    if [ "$have" -gt "$FILE_SIZE" ]; then
      echo "WARN: .part larger than pinned size; restarting" >&2
      rm -f "$out.part"; have=0
    fi
    if [ "$have" -lt "$FILE_SIZE" ]; then
      curl --fail --silent --show-error --location -C - \
        --retry 10 --retry-delay 5 --speed-limit 1024 --speed-time 120 \
        --max-filesize $((FILE_SIZE + 1000000)) --user-agent "$UA" \
        --output "$out.part" "$FILE_URL" \
        || { echo "WARN: transfer interrupted (attempt $attempt)" >&2; sleep 20; continue; }
    fi
    if python3 -I "$TOOL" check-file "$out.part"; then
      mv "$out.part" "$out"
      ok=1
      break
    fi
    echo "WARN: householdvoltage.csv failed validation (attempt $attempt); restarting from zero" >&2
    rm -f "$out.part"
    sleep 20
  done
  [ "$ok" = 1 ] || { echo "FATAL: householdvoltage.csv not fetched with pinned size/md5" >&2; exit 1; }
fi

sha="$(sha256sum "$out" | cut -d' ' -f1)"
echo "$sha  householdvoltage.csv" > "$DOWNLOAD_DIR/householdvoltage.csv.sha256"
echo "sha256 householdvoltage.csv $sha"
if [ -n "$PINNED_SHA256" ] && [ "$sha" != "$PINNED_SHA256" ]; then
  echo "FATAL: sha256 $sha != pinned $PINNED_SHA256" >&2
  exit 1
fi
echo "download_summary bytes=$(du -sb "$DOWNLOAD_DIR" | cut -f1)"
echo "[$(date -Is)] download done dataset=$DATASET_ID"
