#!/usr/bin/env bash
# Fetch the 1,053 Nimbus-7 TOMS V8 Level-3 daily reflectivity grids pinned in
# scripts/plan.tsv (every 5th file of the 5,265-file Y1978..Y1993 listing) from the NASA
# GSFC Atmospheric Chemistry and Dynamics Lab anonymous archive, plus the archive's
# 1README.txt. Sequential, one request at a time with a short pause (no parallel fetches).
#  1. The 16 live yearly listings are fetched and must still yield the pinned plan
#     (same total of 5,265 names, same name at every planned listing index).
#  2. Each grid file must be exactly 162,783 bytes, match its pinned sha256 (when pinned),
#     and fully parse: NIMBUS-7/TOMS REFLECT GEN:04.119 V8 header whose date equals the
#     file name, 288 x 180 grid headers, 180 'lat =' labels, 51,840 fixed-width I3 codes,
#     every code either 999 (fill) or within -99..998 (build drops days with codes > 127). Invalid files are deleted and the
#     run fails; re-running resumes (valid files are kept).
# Earth Probe / Meteor-3 TOMS sibling directories and the aerosol/ozone/uv products are
# never requested.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="nasa_gsfc_toms_nimbus7_l3_reflectivity_pct_i8"
DL="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
PLAN="$RECIPE_DIR/scripts/plan.tsv"
PARSER="$RECIPE_DIR/scripts/toms_refl.py"
ROOT_URL="https://acd-ext.gsfc.nasa.gov/anonftp/toms/nimbus7/data"
BASE="$ROOT_URL/reflectivity"
UA="openzl-public-datasets-toms-download/1.0"
FILE_SIZE=162783

mkdir -p "$DL/listings" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

python3 -I "$PARSER" selftest

# Liveness: one-byte range GET of the first planned file.
first="$(awk -F'\t' 'NR==2{print $3"/"$4}' "$PLAN")"
curl -fsSL --retry 5 --retry-delay 5 --max-time 60 -r 0-0 -o /dev/null --user-agent "$UA" \
  "$BASE/Y$first" || { echo "archive not reachable ($BASE/Y$first)" >&2; exit 1; }

# 1) Live listings must still give the pinned plan.
for y in $(seq 1978 1993); do
  curl -fsSL --retry 10 --retry-delay 5 --max-time 120 --user-agent "$UA" \
    -o "$DL/listings/Y$y.html.part" "$BASE/Y$y/"
  mv "$DL/listings/Y$y.html.part" "$DL/listings/Y$y.html"
  sleep 0.5
done
python3 -I "$PARSER" check-plan "$DL/listings" "$PLAN"

# Upstream README (format and fill-code documentation).
if [[ ! -s "$DL/1README.txt" ]]; then
  curl -fsSL --retry 10 --retry-delay 5 --max-time 120 --user-agent "$UA" \
    -o "$DL/1README.txt.part" "$ROOT_URL/1README.txt"
  mv "$DL/1README.txt.part" "$DL/1README.txt"
fi
grep -q '999 = fill value' "$DL/1README.txt" && grep -q 'Reflectivity data' "$DL/1README.txt" \
  || { echo "1README.txt does not document the reflectivity fill code" >&2; rm -f "$DL/1README.txt"; exit 1; }

# 2) Grid files, sequentially.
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
    rm -f "$out.part"
    if curl -fsS --retry 10 --retry-delay 5 --speed-limit 1024 --speed-time 120 \
        --user-agent "$UA" -o "$out.part" "$BASE/Y$year/$name"; then
      if [[ "$(stat -c %s "$out.part")" == "$FILE_SIZE" ]] && head -c 6 "$out.part" | grep -q '^ Day:'; then
        mv "$out.part" "$out"; ok=1; break
      fi
      echo "  invalid payload attempt=$attempt $name size=$(stat -c %s "$out.part")"
    else
      echo "  curl failed attempt=$attempt $name"
    fi
    sleep $((attempt * 5))
  done
  rm -f "$out.part"
  if [[ $ok -ne 1 ]]; then echo "FAILED $name"; failed=$((failed + 1)); continue; fi
  fetched=$((fetched + 1))
  (( fetched % 100 == 0 )) && echo "[$(date -Is)] fetched $fetched (planned row $n)"
  sleep 0.2
done < "$PLAN"

if [[ $failed -gt 0 ]]; then
  echo "[$(date -Is)] $failed file(s) failed; re-run download.sh to resume" >&2
  exit 1
fi
[[ $n -eq 1053 ]] || { echo "plan has $n rows, expected 1053" >&2; exit 1; }

# 3) Semantic validation of every planned file (deletes invalid ones, then fails).
python3 -I "$PARSER" check-dir "$DL" "$PLAN" > "$DL/files.tsv.tmp"
mv "$DL/files.tsv.tmp" "$DL/files.tsv"
total_bytes="$(du -sb "$DL" | awk '{print $1}')"
echo "[$(date -Is)] download done dataset=$DATASET_ID files=$n newly_fetched=$fetched bytes_on_disk=$total_bytes"
