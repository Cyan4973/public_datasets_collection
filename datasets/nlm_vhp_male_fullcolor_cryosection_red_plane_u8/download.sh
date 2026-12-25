#!/usr/bin/env bash
# Fetch the pinned inputs of nlm_vhp_male_fullcolor_cryosection_red_plane_u8:
#  - Male-Images/README (licence pointer to the NLM Terms and Conditions) and
#    Male-Images/Fullcolor/README (format: 2048x1216, RGB 24 bit non-interleaved,
#    Unix compressed, no header), content-checked
#  - Fullcolor/fullbody/index.html (the explicit index.html suffix is required);
#    must still list exactly a_vm1001..a_vm2878 with the pinned sizes of the
#    every-15th selection in scripts/slices.tsv
#  - the 126 selected a_vmNNNN.raw.Z slices (526,251,873 B), resumable, then
#    size / 1f 9d 90 magic / sha256 (pinned or recorded at first download) checks
#    and a pure-stdlib LZW decode that must give exactly 3*2048*1216 bytes
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="nlm_vhp_male_fullcolor_cryosection_red_plane_u8"
BASE="https://data.lhncbc.nlm.nih.gov/public/Visible-Human/Male-Images"
TABLE="$RECIPE_DIR/scripts/slices.tsv"
DL="$DATA_ROOT/downloads/$DATASET_ID"
SLICE_DIR="$DL/fullbody"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"

mkdir -p "$DL" "$SLICE_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

fetch_small() {
  local url="$1" out="$2"
  rm -f "$out.part"
  curl --fail --silent --show-error --location --retry 5 --retry-delay 3 --retry-all-errors \
    --max-time 300 --max-filesize 5000000 --output "$out.part" "$url"
  mv "$out.part" "$out"
}

# 1) licence pointer and format description
fetch_small "$BASE/README" "$DL/Male-Images_README"
fetch_small "$BASE/Fullcolor/README" "$DL/Fullcolor_README"
grep -q "https://www.nlm.nih.gov/databases/download/terms_and_conditions.html" "$DL/Male-Images_README" || {
  echo "FATAL: Male-Images/README no longer points to the NLM Terms and Conditions" >&2; exit 1; }
grep -q "Frame size:  2048,1216" "$DL/Fullcolor_README" &&
  grep -q "RGB 24 BIT NON INTERLEAVED" "$DL/Fullcolor_README" &&
  grep -q "Header size: NONE" "$DL/Fullcolor_README" || {
  echo "FATAL: Fullcolor/README format description changed" >&2; exit 1; }
echo "readme_ok license=NLM-Terms-and-Conditions format=2048x1216 planar RGB24, no header"

# 2) directory listing -> population and pinned selection check
fetch_small "$BASE/Fullcolor/fullbody/index.html" "$DL/fullbody_index.html"
python3 -I "$RECIPE_DIR/scripts/vhp.py" check-listing --listing "$DL/fullbody_index.html" --table "$TABLE"

# 3) slices (resumable; stall-bounded, never a hard --max-time)
n=0
while IFS=$'\t' read -r name size sha; do
  [ "$name" = "file" ] && continue
  out="$SLICE_DIR/$name"
  n=$((n + 1))
  if [ -f "$out" ] && [ "$(wc -c < "$out" | tr -d ' ')" = "$size" ]; then
    continue
  fi
  rm -f "$out"
  for attempt in 1 2; do
    if [ -f "$out.part" ] && [ "$(wc -c < "$out.part" | tr -d ' ')" -gt "$size" ]; then
      rm -f "$out.part"
    fi
    curl --fail --silent --show-error --location -C - --retry 10 --retry-delay 5 --retry-all-errors \
      --speed-limit 1024 --speed-time 120 --output "$out.part" "$BASE/Fullcolor/fullbody/$name" || true
    got="$(wc -c < "$out.part" 2>/dev/null | tr -d ' ' || echo 0)"
    if [ "$got" = "$size" ]; then
      mv "$out.part" "$out"
      break
    fi
    echo "warning: $name got $got B, expected $size B (attempt $attempt)" >&2
  done
  [ -f "$out" ] || { echo "FATAL: could not fetch $name with the pinned size $size" >&2; exit 1; }
  echo "fetched $n $name $size"
done < "$TABLE"

# 4) semantic validation: size, magic, sha256 (pinned or first-download record), LZW decode length
python3 -I "$RECIPE_DIR/scripts/vhp.py" validate --table "$TABLE" --dl "$SLICE_DIR" \
  --sha-record "$DL/slices_sha256.tsv"

echo "[$(date -Is)] download done dataset=$DATASET_ID bytes=$(du -sb "$DL" | cut -f1)"
