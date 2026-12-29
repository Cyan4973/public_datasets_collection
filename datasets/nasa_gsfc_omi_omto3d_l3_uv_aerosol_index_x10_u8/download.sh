#!/usr/bin/env bash
# Fetch the 2,568 Aura OMI OMTO3d Collection-4 (v004) Level-3 daily UV aerosol index grids
# pinned in scripts/plan.tsv (every 3rd file of the 7,704-file Y2004..Y2025 listing,
# starting at index 1: 2004-10-02 .. 2025-12-30) from the NASA GSFC Atmospheric Chemistry
# and Dynamics Lab anonymous archive, plus the archive's Collection-4 README and the
# producer's aerosol-index README. Sequential, one request at a time with a short pause.
#  1. The 22 live yearly listings are fetched; every planned file name (measurement date +
#     production timestamp) must still be listed. A reprocessing that renames files stops
#     the run instead of silently substituting different files.
#  2. Each grid file must be exactly 202,743 bytes, match its pinned sha256 (when pinned),
#     and fully parse: 'OMI TO3 ADJSTD 360 RES ... Asc' header whose date equals the file
#     name and whose GEN:yy:ddd equals the production date, 360 x 180 grid headers, 180
#     'lat =' labels, 64,800 fixed-width I3 codes, every code 999, 888 or within 1..254.
#     Invalid files are deleted and the run fails; re-running resumes (valid files kept).
# Never requested: Y2026 (near-real-time), Collection3_OLD/, OMTO3e 0.25-degree files,
# the sibling ozone/RCF/overpass products.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="nasa_gsfc_omi_omto3d_l3_uv_aerosol_index_x10_u8"
DL="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
PLAN="$RECIPE_DIR/scripts/plan.tsv"
PARSER="$RECIPE_DIR/scripts/omi_aer.py"
OMI_ROOT="https://acd-ext.gsfc.nasa.gov/anonftp/toms/omi"
BASE="$OMI_ROOT/data/aerosol"
README_URL="$OMI_ROOT/%23%23README_OMI_Collection4_New_Release_2004_2026.txt"
AER_README_URL="https://acd-ext.gsfc.nasa.gov/anonftp/toms/eptoms/data/1_README_Aerosols.txt"
UA="openzl-public-datasets-omi-download/1.0"
FILE_SIZE=202743
PLAN_ROWS=2568

mkdir -p "$DL/listings" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

python3 -I "$PARSER" selftest

# Liveness: one-byte range GET of the first planned file.
first="$(awk -F'\t' 'NR==2{print $3"/"$4}' "$PLAN")"
curl -fsSL --retry 5 --retry-delay 5 --max-time 60 -r 0-0 -o /dev/null --user-agent "$UA" \
  "$BASE/Y$first" || { echo "archive not reachable ($BASE/Y$first)" >&2; exit 1; }

# 1) Live listings must still hold every planned name.
for y in $(seq 2004 2025); do
  curl -fsSL --retry 10 --retry-delay 5 --max-time 120 --user-agent "$UA" \
    -o "$DL/listings/Y$y.html.part" "$BASE/Y$y/"
  mv "$DL/listings/Y$y.html.part" "$DL/listings/Y$y.html"
  sleep 0.5
done
python3 -I "$PARSER" check-plan "$DL/listings" "$PLAN"

# Documentation: Collection-4 release README (product naming incl. 'aer') and the
# producer's aerosol README ('aerosol index X 10', 999 = missing).
fetch_doc() {  # url dest must-contain...
  local url="$1" dest="$2"; shift 2
  if [[ ! -s "$dest" ]]; then
    curl -fsSL --retry 10 --retry-delay 5 --max-time 120 --user-agent "$UA" -o "$dest.part" "$url"
    mv "$dest.part" "$dest"
  fi
  local pat
  for pat in "$@"; do
    grep -aq "$pat" "$dest" || { echo "$dest lacks '$pat'" >&2; rm -f "$dest"; exit 1; }
  done
}
fetch_doc "$README_URL" "$DL/README_OMI_Collection4.txt" 'OMTO3daer' 'data/aerosol'
fetch_doc "$AER_README_URL" "$DL/README_TOMS_Aerosols.txt" 'aerosol index X 10' '999'

# 2) Grid files, sequentially (each 202,743 bytes; resumable via .part + curl -C -).
n=0; fetched=0; failed=0
while IFS=$'\t' read -r seq lidx year name size sha; do
  [[ "$seq" == "seq" || -z "$seq" ]] && continue
  n=$((n + 1))
  mkdir -p "$DL/$year"
  out="$DL/$year/$name"
  if [[ -f "$out" && "$(stat -c %s "$out")" == "$FILE_SIZE" ]]; then
    continue
  fi
  rm -f "$out"
  ok=0
  for attempt in 1 2 3; do
    if [[ -f "$out.part" && "$(stat -c %s "$out.part")" -gt "$FILE_SIZE" ]]; then rm -f "$out.part"; fi
    if curl -fsS -C - --retry 10 --retry-delay 5 --speed-limit 1024 --speed-time 120 \
        --user-agent "$UA" -o "$out.part" "$BASE/Y$year/$name"; then
      if [[ "$(stat -c %s "$out.part")" == "$FILE_SIZE" ]] && head -c 6 "$out.part" | grep -q '^ Day:'; then
        mv "$out.part" "$out"; ok=1; break
      fi
      echo "  invalid payload attempt=$attempt $name size=$(stat -c %s "$out.part")"
      rm -f "$out.part"
    else
      echo "  curl failed attempt=$attempt $name"
    fi
    sleep $((attempt * 5))
  done
  if [[ $ok -ne 1 ]]; then echo "FAILED $name"; failed=$((failed + 1)); continue; fi
  fetched=$((fetched + 1))
  (( fetched % 200 == 0 )) && echo "[$(date -Is)] fetched $fetched (planned row $n)"
  sleep 0.2
done < "$PLAN"

if [[ $failed -gt 0 ]]; then
  echo "[$(date -Is)] $failed file(s) failed; re-run download.sh to resume" >&2
  exit 1
fi
[[ $n -eq $PLAN_ROWS ]] || { echo "plan has $n rows, expected $PLAN_ROWS" >&2; exit 1; }

# 3) Semantic validation of every planned file (deletes invalid ones, then fails).
python3 -I "$PARSER" check-dir "$DL" "$PLAN" > "$DL/files.tsv.tmp"
mv "$DL/files.tsv.tmp" "$DL/files.tsv"
total_bytes="$(du -sb "$DL" | awk '{print $1}')"
echo "[$(date -Is)] download done dataset=$DATASET_ID files=$n newly_fetched=$fetched bytes_on_disk=$total_bytes"
