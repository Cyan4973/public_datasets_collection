#!/usr/bin/env bash
# Download the pinned 297-run subset of the Mendeley Data milling tool-wear
# dataset zpxs87bjt8 (version 3, CC BY 4.0).
#
# Resources (all anonymous):
#   * the public API record https://data.mendeley.com/public-api/datasets/zpxs87bjt8
#     (license, version, per-file id/size/sha256).  Its per-call
#     download_expiry_time field changes, so it is not hash-pinned; instead it is
#     validated (id, version 3, DOI .3, CC BY 4.0, 6,419 files) and every row of
#     runs.tsv must match its file id, size and sha256.
#   * filelist.csv (label table, pinned sha256), from which runs.tsv is
#     re-derived with scripts/select_runs.py and must match byte for byte.
#   * the 297 HDF5 run files listed in runs.tsv, each fetched from
#     https://data.mendeley.com/public-files/datasets/zpxs87bjt8/files/<id>/file_downloaded
#     (302 to a public S3 object) and checked against its pinned size and sha256.
# Files are small (1.5-1.7 MB), fetched whole into .part files and renamed only
# after verification; re-runs skip verified files.  Finally every file's HDF5
# structure is parsed (labels, force dataset shapes/types) by
# scripts/validate_download.py.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="mendeley_milling_toolwear_dynamometer_force_f32"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
API_URL="https://data.mendeley.com/public-api/datasets/zpxs87bjt8"
FILE_BASE="https://data.mendeley.com/public-files/datasets/zpxs87bjt8/files"
FILELIST_ID="01d97477-db7e-480d-b448-1e6c3fc8fe08"
FILELIST_SIZE=241722
FILELIST_SHA256="a9d974cdadf6a00a847dd8ac05bd6ef65a08f927e32fa7356b3ae982f896b5cb"
EXPECTED_FILES=297
EXPECTED_BYTES=492084664
UA="openzl-public-datasets/1.0 ($DATASET_ID)"

mkdir -p "$DOWNLOAD_DIR/runs" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"
export PYTHONDONTWRITEBYTECODE=1

valid_file() {
  local file="$1" size="$2" sha="$3"
  [[ -f "$file" ]] || return 1
  [[ "$(stat -c %s "$file")" == "$size" ]] || return 1
  [[ "$(sha256sum "$file" | awk '{print $1}')" == "$sha" ]]
}

fetch_verified() {
  local url="$1" target="$2" size="$3" sha="$4"
  local attempt
  if valid_file "$target" "$size" "$sha"; then
    return 0
  fi
  for attempt in 1 2 3 4 5; do
    rm -f "$target.part"
    if curl --globoff --fail --silent --show-error --location \
         --retry 10 --retry-delay 5 --retry-all-errors --connect-timeout 30 \
         --speed-limit 1024 --speed-time 120 --max-filesize 5000000 \
         --user-agent "$UA" --output "$target.part" "$url"; then
      if valid_file "$target.part" "$size" "$sha"; then
        mv "$target.part" "$target"
        return 0
      fi
      echo "identity mismatch attempt=$attempt url=$url got_size=$(stat -c %s "$target.part" 2>/dev/null || echo 0)" >&2
    else
      echo "curl failed attempt=$attempt url=$url" >&2
    fi
    sleep $((attempt * 5))
  done
  rm -f "$target.part"
  echo "FATAL: could not fetch a verified copy of $url" >&2
  return 1
}

# ------------------------------------------------------ API record (license, checksums)
rm -f "$DOWNLOAD_DIR/api_record.json.part"
curl --fail --silent --show-error --location --retry 10 --retry-delay 5 --retry-all-errors \
  --connect-timeout 30 --max-time 600 --user-agent "$UA" \
  --output "$DOWNLOAD_DIR/api_record.json.part" "$API_URL"
mv "$DOWNLOAD_DIR/api_record.json.part" "$DOWNLOAD_DIR/api_record.json"
echo "api record fetched bytes=$(stat -c %s "$DOWNLOAD_DIR/api_record.json")"

# --------------------------------------------------------------------- filelist.csv
fetch_verified "$FILE_BASE/$FILELIST_ID/file_downloaded" "$DOWNLOAD_DIR/filelist.csv" \
  "$FILELIST_SIZE" "$FILELIST_SHA256"
echo "filelist.csv ok sha256=$FILELIST_SHA256"

# Re-derive the selection from the fresh API record + filelist and require an
# exact match with the committed runs.tsv (also checks version, DOI, license).
python3 "$RECIPE_DIR/scripts/select_runs.py" "$DOWNLOAD_DIR/api_record.json" "$DOWNLOAD_DIR/filelist.csv" \
  > "$DOWNLOAD_DIR/runs.rederived.tsv"
cmp "$DOWNLOAD_DIR/runs.rederived.tsv" "$RECIPE_DIR/runs.tsv" \
  || { echo "FATAL: runs.tsv does not match the selection re-derived from the API record" >&2; exit 1; }
python3 - "$DOWNLOAD_DIR/api_record.json" <<'PY'
import json, sys
api = json.load(open(sys.argv[1], encoding="utf-8"))
lic = api["data_licence"]
assert lic["short_name"] == "CC BY 4.0" and "creativecommons.org/licenses/by/4.0" in lic["url"], lic
assert len(api["files"]) == 6419, len(api["files"])
assert "dynamometer with a sample rate of 25 kHz" in api["description"]
print(f"api record ok: version={api['version']} doi={api['doi']['id']} licence={lic['short_name']} files={len(api['files'])}")
PY

# ------------------------------------------------------------------------ run files
header="filename	file_id	size	sha256	machine	tool	run	contact_time	wear"
[[ "$(head -n 1 "$RECIPE_DIR/runs.tsv")" == "$header" ]] || { echo "FATAL: runs.tsv header changed" >&2; exit 1; }
count=0; bytes=0; fetched=0; reused=0
while IFS=$'\t' read -r name file_id size sha machine tool run contact wear; do
  [[ "$name" == "filename" ]] && continue
  [[ "$name" =~ ^M[1-3]T[1-9]R[0-9]+C[0-9]+VB[0-9]+\.h5$ ]] || { echo "FATAL: bad filename $name" >&2; exit 1; }
  [[ "$file_id" =~ ^[0-9a-f-]{36}$ ]] || { echo "FATAL: bad file id $file_id" >&2; exit 1; }
  target="$DOWNLOAD_DIR/runs/$name"
  if valid_file "$target" "$size" "$sha"; then
    reused=$((reused + 1))
  else
    fetch_verified "$FILE_BASE/$file_id/file_downloaded" "$target" "$size" "$sha"
    fetched=$((fetched + 1))
  fi
  count=$((count + 1)); bytes=$((bytes + size))
  if (( count % 25 == 0 )); then
    echo "[$(date -Is)] progress files=$count/$EXPECTED_FILES bytes=$bytes fetched=$fetched reused=$reused"
  fi
done < "$RECIPE_DIR/runs.tsv"
[[ "$count" == "$EXPECTED_FILES" ]] || { echo "FATAL: file count $count != $EXPECTED_FILES" >&2; exit 1; }
[[ "$bytes" == "$EXPECTED_BYTES" ]] || { echo "FATAL: byte total $bytes != $EXPECTED_BYTES" >&2; exit 1; }
stray="$(find "$DOWNLOAD_DIR/runs" -type f | wc -l)"
[[ "$stray" == "$EXPECTED_FILES" ]] || { echo "FATAL: $stray files under downloads/runs, expected $EXPECTED_FILES" >&2; exit 1; }
echo "transfer ok files=$count bytes=$bytes fetched=$fetched reused=$reused"

# ------------------------------------------------------------- semantic HDF5 check
python3 "$RECIPE_DIR/scripts/validate_download.py" --runs "$RECIPE_DIR/runs.tsv" --download-dir "$DOWNLOAD_DIR"

echo "[$(date -Is)] download done dataset=$DATASET_ID files=$count bytes=$bytes"
