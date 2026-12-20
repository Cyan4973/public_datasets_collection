#!/usr/bin/env bash
# Download the 4,416 pinned ABI 3730xl fragment-analysis runs (.fsa, ABIF) of
# Harvard Dataverse doi:10.7910/DVN/CXX0TG (version 1.0, CC0 1.0) by datafile
# id, then validate size, MD5, ABIF structure and run-regime tags of each.
# Total 286,404,972 bytes (+ ~2.7 MB dataset JSON).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="dataverse_aspergillus_abi3730xl_fsa_raw_dye_traces_i16"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
FSA_DIR="$DOWNLOAD_DIR/fsa"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
SOURCES="$RECIPE_DIR/sources.tsv"
TOOL="$RECIPE_DIR/scripts/fsa.py"
VERSION_URL="https://dataverse.harvard.edu/api/datasets/:persistentId/versions/1.0?persistentId=doi:10.7910/DVN/CXX0TG"
export ACCESS_BASE="https://dataverse.harvard.edu/api/access/datafile"
export UA="openzl-public-datasets-aspergillus-fsa/1.0"
JOBS="${DOWNLOAD_JOBS:-4}"

mkdir -p "$FSA_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID jobs=$JOBS"

python3 -I "$TOOL" selftest

meta="$DOWNLOAD_DIR/dataset_version_1.0.json"
if [ ! -s "$meta" ] || [ "${FORCE_DOWNLOAD:-0}" = "1" ]; then
  curl --fail --silent --show-error --location --retry 5 --retry-delay 5 --retry-all-errors \
    --max-time 300 --max-filesize 20000000 --user-agent "$UA" \
    --output "$meta.part" "$VERSION_URL"
  mv "$meta.part" "$meta"
fi
python3 -I "$TOOL" check-metadata "$meta" "$SOURCES"

# Liveness: one-byte range GET on the first pinned file (follows the S3 redirect).
first_id="$(awk -F'\t' 'NR==2{print $2}' "$SOURCES")"
curl --fail --silent --show-error --location --max-time 120 --retry 3 --retry-delay 5 \
  --user-agent "$UA" -r 0-0 -o /dev/null "$ACCESS_BASE/$first_id"
echo "liveness ok datafile_id=$first_id"

# Parallel per-file fetch (filenames contain only [A-Za-z0-9_.()-], checked in
# discover.py output). Failures are retried inside fetch_one.sh and any
# residual failure is caught by the validation pass below.
set +e
tail -n +2 "$SOURCES" | awk -F'\t' '{print $1, $2, $3, $4}' \
  | xargs -P "$JOBS" -n 4 bash "$RECIPE_DIR/scripts/fetch_one.sh" "$FSA_DIR"
xs=$?
set -e
echo "fetch_pass xargs_status=$xs"

# Remove anything that is not a pinned file (stale partials, renamed files).
declare -A PINNED=()
while IFS=$'\t' read -r -u 3 filename _rest; do PINNED["$filename"]=1; done 3< <(tail -n +2 "$SOURCES")
removed=0
while IFS= read -r -d '' f; do
  b="$(basename "$f")"
  if [ -z "${PINNED[$b]:-}" ]; then
    rm -f -- "$f"; removed=$((removed + 1)); echo "removed unpinned file=$b"
  fi
done < <(find "$FSA_DIR" -maxdepth 1 -type f -print0)
echo "unpinned_removed=$removed"

python3 -I "$TOOL" check-downloads "$FSA_DIR" "$SOURCES"
count="$(find "$FSA_DIR" -maxdepth 1 -type f -name '*.fsa' | wc -l)"
bytes="$(find "$FSA_DIR" -maxdepth 1 -type f -name '*.fsa' -printf '%s\n' | awk '{s+=$1} END{print s+0}')"
[ "$count" = "4416" ] || { echo "FATAL: expected 4416 files, found $count" >&2; exit 1; }
[ "$bytes" = "286404972" ] || { echo "FATAL: expected 286404972 bytes, found $bytes" >&2; exit 1; }
echo "download_summary files=$count fsa_bytes=$bytes"
echo "[$(date -Is)] download done dataset=$DATASET_ID"
