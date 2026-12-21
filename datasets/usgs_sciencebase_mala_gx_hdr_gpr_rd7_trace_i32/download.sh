#!/usr/bin/env bash
# Fetch the pinned USGS ScienceBase raw 450-MHz GPR zip (doi:10.5066/P15NWH3K)
# plus its small FGDC metadata XML and item JSON (license evidence).
#
# ScienceBase ignores HTTP Range (always 200 + full body), so curl -C - cannot
# resume: each file is fetched whole into a .part, size+MD5 checked, the zip
# inventory validated, then renamed. A valid final file is never re-fetched.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="usgs_sciencebase_mala_gx_hdr_gpr_rd7_trace_i32"
DL_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$DL_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

ITEM_ID="68264839d4be024c53ba49a7"
ITEM_JSON_URL="https://www.sciencebase.gov/catalog/item/${ITEM_ID}?format=json"
XML_URL="https://www.sciencebase.gov/catalog/file/get/${ITEM_ID}?f=__disk__d2%2F2a%2Fed%2Fd22aed5e999725f81156b740e7dac58e19e7ed8f"
XML_NAME="fgdc_metadata.xml"
XML_SIZE=17474
XML_MD5="46c8724b8d3c7725b1de2fbf6d0e7e88"
ZIP_URL="https://www.sciencebase.gov/catalog/file/get/${ITEM_ID}?f=__disk__c1%2Fe0%2F3b%2Fc1e03b6b296392c3459d22c75a2ce9e4da0c5bee"
ZIP_NAME="raw_450-MHz_GPR_near_LosPlanes_BCS_MX.zip"
ZIP_SIZE=118009894
ZIP_MD5="be1cf7803eab3c11aa11d351e91b694c"
UA="openzl-public-datasets-usgs-gpr-rd7/1.0"

# 1. Item JSON (unpinned bytes: lastUpdated drifts) -> check DOI, CC0 rights,
#    and that the raw zip entry still declares the pinned size and MD5.
curl -fsSL --retry 5 --retry-delay 5 --retry-all-errors --max-time 120 \
  --user-agent "$UA" -o "$DL_DIR/item.json.part" "$ITEM_JSON_URL"
python3 -I - "$DL_DIR/item.json.part" "$ZIP_NAME" "$ZIP_SIZE" "$ZIP_MD5" <<'EOF'
import json, sys
path, name, size, md5 = sys.argv[1], sys.argv[2], int(sys.argv[3]), sys.argv[4]
d = json.load(open(path))
ids = [i.get("key", "") for i in d.get("identifiers", [])]
if "doi:10.5066/P15NWH3K" not in ids:
    raise SystemExit(f"ERROR: item DOI changed: {ids}")
rights = d.get("rights", "")
if "CC0" not in rights:
    raise SystemExit(f"ERROR: item rights no longer CC0: {rights!r}")
files = {f.get("name"): f for f in d.get("files", [])}
f = files.get(name)
if f is None:
    raise SystemExit(f"ERROR: {name} not listed in item JSON")
if f.get("size") != size or (f.get("checksum") or {}).get("value") != md5:
    raise SystemExit(f"ERROR: item JSON declares size={f.get('size')} md5={f.get('checksum')}, pinned {size}/{md5}")
print(f"item json ok: rights={rights.strip()!r}")
EOF
mv "$DL_DIR/item.json.part" "$DL_DIR/item.json"

fetch_whole() {  # url target size md5
  local url="$1" target="$2" size="$3" md5="$4"
  if [[ -f "$target" && "$(stat -c %s "$target")" == "$size" ]] \
    && printf '%s  %s\n' "$md5" "$target" | md5sum --check --status; then
    echo "cache_hit $(basename "$target") bytes=$size"
    return 0
  fi
  rm -f "$target.part"
  echo "fetch $(basename "$target") bytes=$size"
  # No -C - (server ignores Range) and no --max-time (stall-based abort only).
  curl -fL --silent --show-error --retry 10 --retry-delay 5 --retry-all-errors \
    --speed-limit 1024 --speed-time 120 --user-agent "$UA" \
    -o "$target.part" "$url"
  local got
  got="$(stat -c %s "$target.part")"
  [[ "$got" == "$size" ]] || { echo "ERROR: size mismatch $(basename "$target") expected=$size got=$got" >&2; exit 1; }
  printf '%s  %s\n' "$md5" "$target.part" | md5sum --check --status \
    || { echo "ERROR: MD5 mismatch $(basename "$target")" >&2; exit 1; }
}

# 2. FGDC metadata XML (pinned) -> CC0 useconst and rd7 description present.
fetch_whole "$XML_URL" "$DL_DIR/$XML_NAME" "$XML_SIZE" "$XML_MD5"
if [[ -f "$DL_DIR/$XML_NAME.part" ]]; then
  mv "$DL_DIR/$XML_NAME.part" "$DL_DIR/$XML_NAME"
fi
grep -q 'Creative Common CC0 1.0 Universal License' "$DL_DIR/$XML_NAME" \
  || { echo "ERROR: FGDC useconst lacks CC0 statement" >&2; exit 1; }
grep -q 'rd7' "$DL_DIR/$XML_NAME" \
  || { echo "ERROR: FGDC metadata does not describe rd7 files" >&2; exit 1; }

# 3. Raw GPR zip (pinned) -> full inventory validation before rename.
fetch_whole "$ZIP_URL" "$DL_DIR/$ZIP_NAME" "$ZIP_SIZE" "$ZIP_MD5"
if [[ -f "$DL_DIR/$ZIP_NAME.part" ]]; then
  python3 -I "$RECIPE_DIR/scripts/gx_rd7.py" check-zip --zip "$DL_DIR/$ZIP_NAME.part"
  mv "$DL_DIR/$ZIP_NAME.part" "$DL_DIR/$ZIP_NAME"
else
  python3 -I "$RECIPE_DIR/scripts/gx_rd7.py" check-zip --zip "$DL_DIR/$ZIP_NAME"
fi

echo "[$(date -Is)] download done dataset=$DATASET_ID"
