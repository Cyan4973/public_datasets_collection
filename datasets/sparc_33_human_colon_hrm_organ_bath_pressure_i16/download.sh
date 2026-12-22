#!/usr/bin/env bash
# Fetch the 22 homogeneous-export recordings (data .txt + _params.txt) of SPARC
# dataset 33 v3 "High resolution manometry" (DOI 10.26275/ryft-516s), pinned
# per subject by S3 object version, size and SHA-256 (scripts/files.tsv), plus
# the Pennsieve Discover dataset record (license evidence) and the pinned
# Description_of_data_files.docx (column layout). Source file names carry
# patient metadata, so files are saved locally as sub-NN.txt / sub-NN_params.txt.
# The 12 excluded recordings (3-decimal and 0.02 s exports) are NOT downloaded.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in
  /*) DATA_ROOT="$DATA_DIR" ;;
  *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;;
esac
DATASET_ID="sparc_33_human_colon_hrm_organ_bath_pressure_i16"
BUCKET="https://sparc-prod-aod-discover-publish50-use1.s3.amazonaws.com"
API_RECORD="https://api.pennsieve.io/discover/datasets/33"
DOCS_URL="$BUCKET/33/files/docs/Description_of_data_files.docx?versionId=qOR1pF3jTCjzT22Ap89tbea4t43iG08R"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
EXPECTED_SUBJECTS=22

mkdir -p "$DOWNLOAD_DIR/primary" "$DOWNLOAD_DIR/license_evidence" "$DOWNLOAD_DIR/docs" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

curl_get() {
  # curl_get <url> <target> <max_bytes>: resumable, stall-bounded (no --max-time).
  curl --fail --silent --show-error --location \
    --retry 10 --retry-delay 5 --speed-limit 1024 --speed-time 120 \
    --max-filesize "$3" -C - --output "$2" "$1"
}

# License evidence: Pennsieve Discover record (small, dynamic JSON; field-checked).
API_JSON="$DOWNLOAD_DIR/license_evidence/pennsieve_discover_dataset_33.json"
curl --fail --silent --show-error --location --retry 5 --retry-delay 5 --max-time 120 \
  --max-filesize 2000000 --output "$API_JSON.part" "$API_RECORD"
mv -f "$API_JSON.part" "$API_JSON"
python3 -I - "$API_JSON" <<'PY'
import json, sys
record = json.load(open(sys.argv[1], encoding="utf-8"))
expected = {"id": 33, "version": 3, "license": "Creative Commons Attribution",
            "doi": "10.26275/ryft-516s", "embargo": False, "status": "PUBLISH_SUCCEEDED"}
bad = {k: record.get(k) for k, v in expected.items() if record.get(k) != v}
if bad:
    sys.exit(f"Pennsieve record 33 changed: {bad}")
PY
echo "license evidence ok: $API_RECORD names 'Creative Commons Attribution', DOI 10.26275/ryft-516s, version 3"

# Column-layout documentation (pinned object version).
DOCS_PATH="$DOWNLOAD_DIR/docs/Description_of_data_files.docx"
if [[ ! -s "$DOCS_PATH" || "$(stat -c %s "$DOCS_PATH")" != "46473" ]]; then
  rm -f "$DOCS_PATH"
  curl_get "$DOCS_URL" "$DOCS_PATH.part" 100000
  mv -f "$DOCS_PATH.part" "$DOCS_PATH"
fi

# Anonymous bucket listing (69 keys, one page) to map subject ids to keys.
LISTING="$DOWNLOAD_DIR/primary_listing.xml"
curl --fail --silent --show-error --location --retry 5 --retry-delay 5 --max-time 120 \
  --max-filesize 5000000 --output "$LISTING.part" \
  "$BUCKET/?list-type=2&prefix=33/files/primary/"
mv -f "$LISTING.part" "$LISTING"
PLAN="$DOWNLOAD_DIR/download_plan.tsv"
python3 -I "$RECIPE_DIR/scripts/resolve_keys.py" --listing "$LISTING" --download-dir "$DOWNLOAD_DIR" > "$PLAN"

count=0
while IFS=$'\t' read -r subject kind url target size; do
  [[ -z "$subject" ]] && continue
  [[ "$kind" == data ]] && count=$((count + 1))
  if [[ -s "$target" && "$(stat -c %s "$target")" == "$size" ]]; then
    continue
  fi
  rm -f "$target"
  if ! curl_get "$url" "$target.part" "$((size + 1))"; then
    echo "retrying from scratch: $subject $kind"
    rm -f "$target.part"
    curl_get "$url" "$target.part" "$((size + 1))"
  fi
  got="$(stat -c %s "$target.part")"
  if [[ "$got" != "$size" ]]; then
    echo "size mismatch for $subject $kind: $got != $size" >&2
    rm -f "$target.part"
    exit 1
  fi
  mv -f "$target.part" "$target"
  echo "[$(date -Is)] fetched $subject $kind ($size bytes)"
done < "$PLAN"

if [[ "$count" != "$EXPECTED_SUBJECTS" ]]; then
  echo "plan lists $count recordings, expected $EXPECTED_SUBJECTS" >&2
  exit 1
fi

python3 -I "$RECIPE_DIR/scripts/validate_download.py" --download-dir "$DOWNLOAD_DIR"

echo "[$(date -Is)] download done dataset=$DATASET_ID"
