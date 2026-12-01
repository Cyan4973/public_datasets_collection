#!/usr/bin/env bash
# Documents how sources.tsv was resolved (run once by the author; NOT part of
# download/build). Steps:
#  1. fetch the five volume MD5 lists of LRO-L-MRFLRO-4-CDR-V1.0 (~20 MB) and the
#     cumulative index lromrf_0005/index/cumindex.tab (26 MB, MD5-checked);
#  2. candidates = X-band baseline Level-1 strips lxb_<orbit>_1cd_xiu_*_v1.img
#     whose cumindex START_TIME is before 2010-12-26 (errata.txt: no RF
#     transmission afterwards, data look like noise);
#  3. fetch every candidate label (MD5-checked), validate it (BASELINE_X, 7140 MHz,
#     4 PC_REAL sample-interleaved bands with the expected BAND_NAMEs, 75 m
#     pixels) and drop off-nominal incidence angles outside 43-57 degrees;
#  4. pick COUNT strips evenly spaced over the orbit-sorted eligible list, HEAD
#     their images (size must equal LINES*LINE_SAMPLES*16) and write sources.tsv.
#
# usage: bash discover.sh [SCRATCH_DIR] [COUNT]
set -euo pipefail
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SCRATCH="${1:-/tmp/autocollect/nasa_pds_lro_minirf_xband_l1_polarimetric_f32/discover}"
COUNT="${2:-90}"
BASE="https://pds-geosciences.wustl.edu/lro/lro-l-mrflro-4-cdr-v1"
MD5_LISTS=(lromrf_0001_251216 lromrf_0002_251216 lromrf_0003_251216 lromrf_0004_251215 lromrf_0005_251215)
CURL=(curl --fail --silent --show-error --location --retry 8 --retry-delay 5 --retry-all-errors --max-time 600)
TOOL="$RECIPE_DIR/scripts/minirf.py"
mkdir -p "$SCRATCH/labels"

md5_paths=()
for m in "${MD5_LISTS[@]}"; do
  [ -s "$SCRATCH/$m.md5" ] || "${CURL[@]}" -o "$SCRATCH/$m.md5" "$BASE/$m.md5"
  md5_paths+=("$SCRATCH/$m.md5")
done
[ -s "$SCRATCH/cumindex.tab" ] || "${CURL[@]}" -o "$SCRATCH/cumindex.tab" "$BASE/lromrf_0005/index/cumindex.tab"
want=$(grep -i 'lromrf_0005.index.cumindex\.tab' "$SCRATCH/lromrf_0005_251215.md5" | awk '{print tolower($1)}')
[ "$(md5sum "$SCRATCH/cumindex.tab" | cut -d' ' -f1)" = "$want" ] || { echo "FATAL: cumindex.tab MD5 mismatch" >&2; exit 1; }

python3 -I "$TOOL" candidates --md5 "${md5_paths[@]}" --cumindex "$SCRATCH/cumindex.tab" --out "$SCRATCH/candidates.tsv"
tail -n +2 "$SCRATCH/candidates.tsv" | while IFS=$'\t' read -r product rel_dir _rest; do
  [ -s "$SCRATCH/labels/$product.lbl" ] || "${CURL[@]}" -o "$SCRATCH/labels/$product.lbl" "$BASE/$rel_dir/$product.lbl" < /dev/null
done
python3 -I "$TOOL" select --candidates "$SCRATCH/candidates.tsv" --labels-dir "$SCRATCH/labels" \
  --count "$COUNT" --out "$SCRATCH/selected.tsv"

: > "$SCRATCH/heads.txt"
tail -n +2 "$SCRATCH/selected.tsv" | while IFS=$'\t' read -r product rel_dir _rest; do
  size=$("${CURL[@]}" --head "$BASE/$rel_dir/$product.img" < /dev/null | tr -d '\r' \
    | awk -F': ' 'tolower($1) == "content-length" { v = $2 } END { print v }')
  printf '%s\t%s\n' "$product" "$size" >> "$SCRATCH/heads.txt"
done
python3 -I "$TOOL" discover-finish --selected "$SCRATCH/selected.tsv" --labels-dir "$SCRATCH/labels" \
  --heads "$SCRATCH/heads.txt" --out "$SCRATCH/sources.tsv"
echo "wrote $SCRATCH/sources.tsv (copy to $RECIPE_DIR/sources.tsv after review)"
