#!/usr/bin/env bash
# Discovery (run once by the recipe author; download.sh does NOT call it).
# Pins sources.tsv: the hydro-flattening breakline shapefiles to collect.
#   1. anonymous S3 ListObjectsV2 (delimiter "/") of
#      StagedProducts/Elevation/metadata/ -> projects -> subprojects ->
#      every "breaklines/" folder, then a full listing of each folder
#   2. candidate .shp filter by key and size (scripts/breakline_z.py candidates)
#   3. per candidate: 100-byte shapefile header range + the sibling .prj
#      (shape type, Z range, horizontal / vertical units)
#   4. per header-eligible candidate: first 65,536 bytes, parsed for complete
#      records -> Z 0.001-lattice regime and placeholder checks
#   5. lattice survivors: the .shx index, then four 32 KiB windows starting at
#      record boundaries near 25/50/75/100% of the file -> refined regime
#   6. selection (scripts/breakline_z.py select) -> sources.tsv, regime.txt
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
DATASET_ID="usgs_3dep_hydroflattening_breakline_vertex_z_f64"
WORK="${WORK:-$REPO_ROOT/$DATA_DIR/discovery/$DATASET_ID}"
LOG_DIR="$REPO_ROOT/$DATA_DIR/logs/$DATASET_ID"
PY="python3 -I $RECIPE_DIR/scripts/breakline_z.py"
LS="python3 -I $RECIPE_DIR/scripts/s3list.py"
BASE="https://prd-tnm.s3.amazonaws.com"
ROOT_PREFIX="StagedProducts/Elevation/metadata/"
UA="openzl-public-datasets-usgs-3dep-breakline-discover/1.0"
PAR="${PAR:-16}"

mkdir -p "$WORK"/{list,probe} "$LOG_DIR"
exec > >(tee "$LOG_DIR/discover.latest.log") 2>&1
echo "[$(date -Is)] discover start work=$WORK"
export BASE UA LS WORK

# s3ls PREFIX DELIM(0|1) OUTSTEM : paginated ListObjectsV2 into OUTSTEM.NNN.xml
s3ls() {
  local prefix="$1" delim="$2" stem="$3" page=0 ct="" out
  rm -f "$stem".*.xml
  while :; do
    page=$((page + 1))
    out="$stem.$(printf %03d "$page").xml"
    local args=(--data-urlencode "list-type=2" --data-urlencode "prefix=$prefix")
    [[ "$delim" == 1 ]] && args+=(--data-urlencode "delimiter=/")
    [[ -n "$ct" ]] && args+=(--data-urlencode "continuation-token=$ct")
    curl -fsSG --retry 5 --retry-delay 3 --max-time 120 -A "$UA" "${args[@]}" "$BASE/" -o "$out"
    ct="$($LS next "$out")"
    [[ -z "$ct" ]] && break
  done
}
export -f s3ls

stem_of() { printf '%s' "$1" | md5sum | cut -c1-16; }
export -f stem_of

# --- 1. listings ------------------------------------------------------------
s3ls "$ROOT_PREFIX" 1 "$WORK/list/root"
$LS prefixes "$WORK"/list/root.*.xml > "$WORK/projects.txt"
echo "projects=$(wc -l < "$WORK/projects.txt")"

list_children() {  # prefix -> writes its delimiter listing
  local p="$1"; local s; s="$(stem_of "$p")"
  [[ -s "$WORK/list/d_$s.001.xml" ]] || s3ls "$p" 1 "$WORK/list/d_$s"
}
export -f list_children

xargs -a "$WORK/projects.txt" -P "$PAR" -I{} bash -c 'list_children "$1"' _ {}
$LS children "$WORK/list" d "$WORK/projects.txt" > "$WORK/level2.txt"
grep '/breaklines/$' "$WORK/level2.txt" > "$WORK/bldirs.txt" || true
grep -v '/breaklines/$' "$WORK/level2.txt" > "$WORK/subprojects.txt"
echo "subprojects=$(wc -l < "$WORK/subprojects.txt")"

xargs -a "$WORK/subprojects.txt" -P "$PAR" -I{} bash -c 'list_children "$1"' _ {}
$LS children "$WORK/list" d "$WORK/subprojects.txt" | grep '/breaklines/$' >> "$WORK/bldirs.txt" || true
sort -u -o "$WORK/bldirs.txt" "$WORK/bldirs.txt"
echo "breakline_dirs=$(wc -l < "$WORK/bldirs.txt")"

list_full() {
  local p="$1"; local s; s="$(stem_of "$p")"
  [[ -s "$WORK/list/f_$s.001.xml" ]] || s3ls "$p" 0 "$WORK/list/f_$s"
}
export -f list_full
xargs -a "$WORK/bldirs.txt" -P "$PAR" -I{} bash -c 'list_full "$1"' _ {}
$LS children-keys "$WORK/list" f "$WORK/bldirs.txt" > "$WORK/blkeys.tsv"
echo "breakline_keys=$(wc -l < "$WORK/blkeys.tsv")"

# --- 2. key / size candidates ----------------------------------------------
$PY candidates --keys "$WORK/blkeys.tsv" --out "$WORK/candidates.tsv"

# --- 3. header + prj probes --------------------------------------------------
probe_head() {
  local key="$1" etag="$2"; local s; s="$(stem_of "$key")"
  local h="$WORK/probe/$s.head" j="$WORK/probe/$s.prj"
  [[ -s "$h" ]] || curl -fsS --retry 5 --retry-delay 3 --max-time 60 -A "$UA" \
      -H "If-Match: \"$etag\"" -r 0-99 "$BASE/$key" -o "$h" || rm -f "$h"
  [[ -e "$j" ]] || curl -fsS --retry 5 --retry-delay 3 --max-time 60 -A "$UA" \
      "$BASE/${key%.shp}.prj" -o "$j" || : > "$j"
}
export -f probe_head
tail -n +2 "$WORK/candidates.tsv" | cut -f1,3 | \
  xargs -P "$PAR" -L1 bash -c 'probe_head "$1" "$2"' _
$PY headers --candidates "$WORK/candidates.tsv" --probe-dir "$WORK/probe" --out "$WORK/headers.tsv"

# --- 4. first-64-KiB record probes ----------------------------------------
probe_chunk() {
  local key="$1" etag="$2"; local s; s="$(stem_of "$key")"
  local c="$WORK/probe/$s.chunk"
  [[ -s "$c" ]] || curl -fsS --retry 5 --retry-delay 3 --max-time 120 -A "$UA" \
      -H "If-Match: \"$etag\"" -r 0-65535 "$BASE/$key" -o "$c" || rm -f "$c"
}
export -f probe_chunk
awk -F'\t' 'NR > 1 && $NF == "ok" {print $1 "\t" $3}' "$WORK/headers.tsv" | \
  xargs -P "$PAR" -L1 bash -c 'probe_chunk "$1" "$2"' _
$PY chunks --headers "$WORK/headers.tsv" --probe-dir "$WORK/probe" --out "$WORK/probed.tsv"

# --- 5. shx-aligned record windows deeper in the file -------------------------
# (lattice-regime survivors and files whose first record exceeds 64 KiB)
probe_shx() {
  local key="$1" etag="$2"; local s; s="$(stem_of "$key")"
  local x="$WORK/probe/$s.shx"
  [[ -s "$x" ]] || curl -fsS --retry 5 --retry-delay 3 --max-time 120 -A "$UA" \
      -H "If-Match: \"$etag\"" "$BASE/${key%.shp}.shx" -o "$x" || rm -f "$x"
}
export -f probe_shx
python3 -I -c '
import csv, sys
for r in csv.DictReader(open(sys.argv[1]), delimiter="\t"):
    if (r["status"] == "ok" and r["probe_regime"] == "lattice") or r["status"] == "probe_few_z":
        print(r["key"] + "\t" + r["shx_etag"])
' "$WORK/probed.tsv" | xargs -P "$PAR" -L1 bash -c 'probe_shx "$1" "$2"' _
$PY windows --probed "$WORK/probed.tsv" --probe-dir "$WORK/probe" --out "$WORK/windows.tsv"
probe_window() {
  local key="$1" etag="$2" a="$3" b="$4" name="$5"
  local w="$WORK/probe/$name"
  [[ -s "$w" ]] || curl -fsS --retry 5 --retry-delay 3 --max-time 120 -A "$UA" \
      -H "If-Match: \"$etag\"" -r "$a-$b" "$BASE/$key" -o "$w" || rm -f "$w"
}
export -f probe_window
xargs -a "$WORK/windows.tsv" -P "$PAR" -L1 bash -c 'probe_window "$1" "$2" "$3" "$4" "$5"' _
$PY refine --probed "$WORK/probed.tsv" --probe-dir "$WORK/probe" --out "$WORK/refined.tsv"

# --- 6. selection --------------------------------------------------------------
# Regime: the 0.001-lattice regime is the plurality (see README); only it is kept.
REGIME="${REGIME:-lattice}"
$PY select --probed "$WORK/refined.tsv" --regime "$REGIME" --out "$RECIPE_DIR/sources.tsv"
echo "$REGIME" > "$RECIPE_DIR/regime.txt"
echo "[$(date -Is)] discover done"
