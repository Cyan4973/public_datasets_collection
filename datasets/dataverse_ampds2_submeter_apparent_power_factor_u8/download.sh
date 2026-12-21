#!/usr/bin/env bash
# Fetch the APF column of the 21 per-meter Electricity_<METER>.tab files of
# AMPds2 (Harvard Dataverse doi:10.7910/DVN/FIE0S4, version 3.1, CC BY 4.0)
# through the Dataverse column-subset API, plus the version JSON and each
# file's DDI. Only the APF column is transferred (~5 MB per meter).
#
# Subset responses are generated on the fly (no static checksum). Each one is
# checked semantically and against the UNF v6 fingerprint of the APF variable
# pinned in sources.tsv from the DDI; a mismatch is fatal.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="dataverse_ampds2_submeter_apparent_power_factor_u8"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
SOURCES="$RECIPE_DIR/sources.tsv"
TOOL="$RECIPE_DIR/scripts/ampds_apf.py"
VERSION_URL="https://dataverse.harvard.edu/api/datasets/:persistentId/versions/3.1?persistentId=doi:10.7910/DVN/FIE0S4"
ACCESS_BASE="https://dataverse.harvard.edu/api/access/datafile"
UA="openzl-public-datasets-ampds2-apf/1.0"

mkdir -p "$DOWNLOAD_DIR/ddi" "$DOWNLOAD_DIR/subsets" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

python3 -I "$TOOL" selftest

small_get() {  # url out max_bytes
  curl --fail --silent --show-error --location --retry 5 --retry-delay 5 --retry-all-errors \
    --max-time 300 --max-filesize "$3" --user-agent "$UA" --output "$2.part" "$1"
  mv "$2.part" "$2"
}

# 1. Pinned version metadata: release state, CC BY 4.0 terms, the 21 files.
meta="$DOWNLOAD_DIR/dataset_version_3.1.json"
small_get "$VERSION_URL" "$meta" 5000000
python3 -I "$TOOL" check-metadata "$meta" "$SOURCES"

# 2. Per meter: DDI (caseQnty, APF varId, UNF) then the APF column subset.
fetched=0
cached=0
while IFS=$'\t' read -r -u 3 meter file_id filename var_id case_qnty unf _rest; do
  ddi="$DOWNLOAD_DIR/ddi/Electricity_${meter}.ddi.xml"
  small_get "$ACCESS_BASE/$file_id/metadata/ddi" "$ddi" 2000000
  python3 -I "$TOOL" check-ddi "$ddi" "$meter" "$SOURCES"

  out="$DOWNLOAD_DIR/subsets/Electricity_${meter}_APF.tab"
  if [ -f "$out" ] && [ "${FORCE_DOWNLOAD:-0}" != "1" ] \
     && python3 -I "$TOOL" check-subset "$out" "$meter" "$SOURCES" > /dev/null 2>&1; then
    echo "cached $meter"
    cached=$((cached + 1))
    continue
  fi
  rm -f "$out"
  ok=0
  for attempt in 1 2 3 4; do
    rm -f "$out.part"
    # The subset is generated server-side per request, so a failed transfer
    # is restarted from zero rather than resumed.
    if curl --fail --silent --show-error --location \
         --retry 10 --retry-delay 10 --retry-all-errors \
         --speed-limit 1024 --speed-time 120 --max-filesize 30000000 \
         --user-agent "$UA" --output "$out.part" \
         "$ACCESS_BASE/$file_id?variables=$var_id"; then
      if python3 -I "$TOOL" check-subset "$out.part" "$meter" "$SOURCES"; then
        mv "$out.part" "$out"
        ok=1
        break
      fi
      echo "WARN: $meter subset failed validation (attempt $attempt)" >&2
    else
      echo "WARN: $meter subset transfer failed (attempt $attempt)" >&2
    fi
    sleep 15
  done
  [ "$ok" = 1 ] || { rm -f "$out.part"; echo "FATAL: $meter ($filename, $var_id) not fetched with pinned $unf" >&2; exit 1; }
  echo "fetched $meter $filename var=$var_id bytes=$(stat -c %s "$out")"
  fetched=$((fetched + 1))
done 3< <(tail -n +2 "$SOURCES")

count="$(find "$DOWNLOAD_DIR/subsets" -maxdepth 1 -name 'Electricity_*_APF.tab' | wc -l)"
[ "$count" = "21" ] || { echo "FATAL: expected 21 subsets, found $count" >&2; exit 1; }
echo "download_summary subsets=$count fetched=$fetched cached=$cached bytes=$(du -sb "$DOWNLOAD_DIR" | cut -f1)"
echo "[$(date -Is)] download done dataset=$DATASET_ID"
