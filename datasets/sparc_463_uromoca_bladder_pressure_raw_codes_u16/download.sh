#!/usr/bin/env bash
# Fetch the 58 SPARC dataset 463 (v1, DOI 10.26275/mame-wudp) LabVIEW receiver
# CSVs that carry a UroMOCA raw pressure-code column, pinned by S3 object
# version, size and Pennsieve composite sha256 (scripts/files.tsv), plus the
# Pennsieve Discover dataset record (license evidence) and the dataset README.
# The 5 reference-catheter-only CSVs and all non-CSV files are NOT downloaded.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in
  /*) DATA_ROOT="$DATA_DIR" ;;
  *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;;
esac
DATASET_ID="sparc_463_uromoca_bladder_pressure_raw_codes_u16"
BUCKET="https://sparc-prod-aod-discover-publish50-use1.s3.amazonaws.com/463/files"
API_RECORD="https://api.pennsieve.io/discover/datasets/463"
README_VERSION="gNWHRdXLI3eknSKktH3DDnljPaBc._z4"
README_SIZE=3187
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
EXPECTED_FILES=58

mkdir -p "$DOWNLOAD_DIR/primary" "$DOWNLOAD_DIR/license_evidence" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

curl_get() {
  # curl_get <url> <target> <max_bytes>
  curl --fail --silent --show-error --location \
    --retry 10 --retry-delay 5 --speed-limit 1024 --speed-time 120 \
    --max-filesize "$3" -C - --output "$2" "$1"
}

# License evidence: Pennsieve Discover record (small JSON, dynamic, not hash-pinned).
API_JSON="$DOWNLOAD_DIR/license_evidence/pennsieve_discover_dataset_463.json"
curl --fail --silent --show-error --location --retry 5 --retry-delay 5 --max-time 120 \
  --max-filesize 2000000 --output "$API_JSON.part" "$API_RECORD"
mv -f "$API_JSON.part" "$API_JSON"
python3 -I - "$API_JSON" <<'PY'
import json, sys
record = json.load(open(sys.argv[1], encoding="utf-8"))
expected = {"id": 463, "version": 1, "license": "Creative Commons Attribution",
            "doi": "10.26275/mame-wudp", "embargo": False}
bad = {k: record.get(k) for k, v in expected.items() if record.get(k) != v}
if bad:
    sys.exit(f"Pennsieve record 463 changed: {bad}")
PY
echo "license evidence ok: $API_RECORD names 'Creative Commons Attribution', DOI 10.26275/mame-wudp"

# Dataset README (pinned object version + size).
README_PATH="$DOWNLOAD_DIR/license_evidence/README.md"
if [[ ! -s "$README_PATH" ]]; then
  curl_get "$BUCKET/README.md?versionId=$README_VERSION" "$README_PATH.part" 100000
  mv -f "$README_PATH.part" "$README_PATH"
fi
if [[ "$(stat -c %s "$README_PATH")" != "$README_SIZE" ]] || ! grep -q "UroMOCA" "$README_PATH"; then
  echo "README.md size/content mismatch" >&2
  rm -f "$README_PATH"
  exit 1
fi

count=0
while IFS=$'\t' read -r key version size sha layout; do
  [[ -z "$key" || "$key" == \#* ]] && continue
  [[ "$layout" == EXCLUDE* ]] && continue
  if [[ ! "$key" =~ ^sub-Pig[0-9]+/[A-Za-z0-9._/-]+\.csv$ ]]; then
    echo "unexpected key: $key" >&2
    exit 1
  fi
  target="$DOWNLOAD_DIR/primary/$key"
  mkdir -p "$(dirname "$target")"
  count=$((count + 1))
  if [[ -s "$target" && "$(stat -c %s "$target")" == "$size" ]]; then
    continue
  fi
  rm -f "$target"
  url="$BUCKET/primary/$key?versionId=$version"
  if ! curl_get "$url" "$target.part" "$((size + 1))"; then
    echo "retrying from scratch: $key"
    rm -f "$target.part"
    curl_get "$url" "$target.part" "$((size + 1))"
  fi
  got="$(stat -c %s "$target.part")"
  if [[ "$got" != "$size" ]]; then
    echo "size mismatch for $key: $got != $size" >&2
    rm -f "$target.part"
    exit 1
  fi
  mv -f "$target.part" "$target"
  if (( count % 10 == 0 )); then
    echo "[$(date -Is)] fetched files=$count/$EXPECTED_FILES"
  fi
done < "$RECIPE_DIR/scripts/files.tsv"

if [[ "$count" != "$EXPECTED_FILES" ]]; then
  echo "inventory lists $count included files, expected $EXPECTED_FILES" >&2
  exit 1
fi

python3 -I "$RECIPE_DIR/scripts/validate_download.py" --download-dir "$DOWNLOAD_DIR"

echo "[$(date -Is)] download done dataset=$DATASET_ID"
