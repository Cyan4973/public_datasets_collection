#!/usr/bin/env bash
# Documents how layout.json, selected_shots.tsv and sources.tsv were resolved.
# Uses metadata probes only (S3 listings, amm/tcutoff/0 per shot, the amm
# .zattrs/.zarray objects), plus time/0 and incon/0.0 (and incon/0.1 when the
# cut-off is past t = 1.0 s) of each tried shot (~0.3-0.6 MB) for the light data
# check. It is not part of the download/build path; rerun only to re-pin.
# Scratch goes to DISCOVERY_DIR (default $DATA_DIR/discovery/<id>).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) ;; *) DATA_DIR="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="fairmast_amm_efit_vessel_induced_current_f64"
WORK="${DISCOVERY_DIR:-$DATA_DIR/discovery/$DATASET_ID}"
ROOT="https://s3.echo.stfc.ac.uk/mast"
BASE="$ROOT/level1/shots"
H="python3 -I $RECIPE_DIR/scripts/amm_common.py"
RANGE_LO=28000      # amm (EFIT wall model) exists from shot 28412; none below (404)
RANGE_HI=30474      # last MAST shot in the archive is 30473
REF_SHOT=30420      # reference shot for the pinned layout
NBINS=50

mkdir -p "$WORK/listing" "$WORK/tc" "$WORK/shots"
exec > >(tee "$WORK/discover.latest.log") 2>&1
echo "[$(date -Is)] discover start"

fetch() { curl --globoff -fsS -L --retry 10 --retry-delay 5 --retry-all-errors --max-time 120 -o "$2.part" "$1" && mv "$2.part" "$2"; }
cached() { [[ -s "$2" ]] || { mkdir -p "$(dirname "$2")"; fetch "$1" "$2"; }; }
export -f fetch cached

# 1. Full shot listing (S3 ListObjectsV2 with delimiter, paginated).
rm -f "$WORK"/listing/page_*.xml
cursor=""
page=0
while :; do
  url="$ROOT/?list-type=2&delimiter=/&prefix=level1/shots/&max-keys=1000"
  if [[ -n "$cursor" ]]; then
    url="$url&continuation-token=$(python3 -I -c 'import sys,urllib.parse;print(urllib.parse.quote(sys.argv[1],safe=""))' "$cursor")"
  fi
  f="$WORK/listing/page_$(printf %03d "$page").xml"
  fetch "$url" "$f"
  cursor="$($H token "$f")"
  page=$((page + 1))
  [[ -n "$cursor" ]] || break
done
$H shots "$WORK"/listing/page_*.xml > "$WORK/shots.txt"
echo "listed_shots=$(wc -l < "$WORK/shots.txt") first=$(head -1 "$WORK/shots.txt") last=$(tail -1 "$WORK/shots.txt")"

# 2. amm/tcutoff/0 (8-byte LE double) for every listed shot in range; 404 -> no amm.
probe_tc() {
  local shot="$1" f="$WORK/tc/$1" code
  [[ -e "$f" || -e "$f.none" ]] && return 0
  code="$(curl --globoff -sS -L --retry 5 --retry-delay 2 --retry-all-errors --max-time 60 -o "$f.part" \
    -w '%{http_code}' "$BASE/$shot.zarr/amm/tcutoff/0" || true)"
  if [[ "$code" == 404 ]]; then : > "$f.none"; rm -f "$f.part"
  elif [[ "$code" == 200 ]]; then mv "$f.part" "$f"
  else rm -f "$f.part"; echo "shot=$shot tcutoff_http=$code" >&2; fi
  return 0
}
export -f probe_tc
export WORK BASE
awk -v lo="$RANGE_LO" -v hi="$RANGE_HI" '$1>=lo && $1<hi' "$WORK/shots.txt" > "$WORK/range_shots.txt"
xargs -P 8 -I{} bash -c 'probe_tc {}' < "$WORK/range_shots.txt"
: > "$WORK/tcutoff.tsv"
missing=0; with_amm=0; no_amm=0
while read -r shot; do
  if [[ -s "$WORK/tc/$shot" ]]; then
    with_amm=$((with_amm + 1))
    printf '%s\t%s\n' "$shot" "$($H tcutoff "$WORK/tc/$shot")" >> "$WORK/tcutoff.tsv"
  elif [[ -e "$WORK/tc/$shot.none" ]]; then no_amm=$((no_amm + 1))
  else missing=$((missing + 1)); fi
done < "$WORK/range_shots.txt"
[[ "$missing" == 0 ]] || { echo "$missing shots have neither tcutoff nor a 404 marker; rerun" >&2; exit 1; }
awk -F'\t' '$2 >= 0.2' "$WORK/tcutoff.tsv" | cut -f1 > "$WORK/eligible.txt"
echo "range=[$RANGE_LO,$RANGE_HI) listed=$(wc -l < "$WORK/range_shots.txt") with_amm=$with_amm no_amm=$no_amm" \
  "tcutoff_zero=$(awk -F'\t' '$2 == 0' "$WORK/tcutoff.tsv" | wc -l)" \
  "tcutoff_0_to_0.2=$(awk -F'\t' '$2 > 0 && $2 < 0.2' "$WORK/tcutoff.tsv" | wc -l)" \
  "eligible_tcutoff_ge_0.2=$(wc -l < "$WORK/eligible.txt")"

# Fetch the pinned .zattrs/.zarray metadata objects of one shot (4 parallel curls).
fetch_meta() {
  local shot="$1" d="$WORK/shots/$1/amm"
  awk -F'\t' '$1=="meta" {print $3}' "$WORK/shots/$shot/rows.tsv" |
    xargs -P 4 -I{} bash -c 'cached "$0/{}" "$1/{}"' "$BASE/$shot.zarr/amm" "$d"
}

# 3. Reference layout from shot REF_SHOT.
d="$WORK/shots/$REF_SHOT"
cached "$ROOT/?list-type=2&prefix=level1/shots/$REF_SHOT.zarr/amm/&max-keys=1000" "$d/listing.xml"
for k in .zattrs time/.zarray tcutoff/.zarray; do cached "$BASE/$REF_SHOT.zarr/amm/$k" "$d/amm/$k"; done
for e in botcol endcrown_l endcrown_u incon lhorw mid p2larm1 p2larm2 p2larm3 p2ldivpl1 p2ldivpl2 \
         p2uarm1 p2uarm2 p2uarm3 p2udivpl1 p2udivpl2 ring rodgr topcol uhorw vertw; do
  for k in .zarray .zattrs; do cached "$BASE/$REF_SHOT.zarr/amm/$e/$k" "$d/amm/$e/$k"; done
done
$H make-layout "$d/amm" "$WORK/layout.json"
if [[ -s "$RECIPE_DIR/layout.json" ]] && ! cmp -s "$WORK/layout.json" "$RECIPE_DIR/layout.json"; then
  echo "reference layout changed versus the pinned layout.json" >&2; exit 1
fi
cp "$WORK/layout.json" "$RECIPE_DIR/layout.json"
LAYOUT="$RECIPE_DIR/layout.json"

# 4. NBINS windows of equal rank width over the eligible shots; in each window
#    take the first shot (ascending) whose amm prefix lists every pinned object
#    with a plain-MD5 ETag, whose metadata matches layout.json (same 21 element
#    arrays, shapes, chunking, units kA, channel descriptions), whose cut-off
#    lies on the 0.2 ms time grid, and whose incon rows 0-2 pass the data check
#    (no NaN, exact zeros only past the cut-off, <= 1% zeros before it, >= 1000
#    distinct values, non-zero at the cut-off index), and whose first-column
#    chunks are all >= 3 bytes per computed value (rejects all-zero arrays).
sources_tmp="$WORK/sources.tsv.tmp"
shots_tmp="$WORK/selected_shots.tsv.tmp"
printf 'kind\tshot\tname\tsize_bytes\tmd5\turl\n' > "$sources_tmp"
printf 'bin\twindow_first\twindow_last\tshot\ttried_in_window\tida_file\tt0_s\ttcutoff_s\tn_keep\tincon_max_zero_share\tincon_min_distinct\n' > "$shots_tmp"
while read -r bin rest; do
  read -r -a win <<<"$rest"
  chosen=""
  tried=0
  for shot in "${win[@]}"; do
    tried=$((tried + 1))
    d="$WORK/shots/$shot"
    mkdir -p "$d/amm"
    cached "$ROOT/?list-type=2&prefix=level1/shots/$shot.zarr/amm/&max-keys=1000" "$d/listing.xml"
    if ! out="$($H objects "$LAYOUT" "$shot" "$d/listing.xml" > "$d/rows.tsv")"; then
      echo "shot=$shot $(cat "$d/rows.tsv")"; continue
    fi
    fetch_meta "$shot"
    if ! out="$($H check-meta "$LAYOUT" "$d/amm")"; then echo "shot=$shot $out"; continue; fi
    cached "$BASE/$shot.zarr/amm/time/0" "$d/amm/time/0"
    cached "$BASE/$shot.zarr/amm/tcutoff/0" "$d/amm/tcutoff/0"
    cached "$BASE/$shot.zarr/amm/incon/0.0" "$d/amm/incon/0.0"
    # Cut-off at or past t ~ 1.0 s: the kept span reaches the second column chunk.
    if python3 -I -c 'import struct,sys;sys.exit(0 if struct.unpack("<d",open(sys.argv[1],"rb").read())[0]>=0.99 else 1)' "$d/amm/tcutoff/0"; then
      cached "$BASE/$shot.zarr/amm/incon/0.1" "$d/amm/incon/0.1"
    fi
    if ! pout="$($H probe "$LAYOUT" "$d/amm" "$d/rows.tsv")"; then echo "shot=$shot $pout"; continue; fi
    ida="$(python3 -I -c 'import json,sys;print(json.load(open(sys.argv[1]))["file_name"])' "$d/amm/.zattrs")"
    echo "shot=$shot SELECTED bin=$bin window=${win[0]}..${win[-1]} tried=$tried ida=$ida $pout"
    cat "$d/rows.tsv" >> "$sources_tmp"
    eval "$(echo "$pout" | tr ' ' '\n' | sed 's/^/p_/')"
    printf '%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\n' "$bin" "${win[0]}" "${win[-1]}" "$shot" "$tried" "$ida" \
      "$p_t0" "$p_tcutoff" "$p_n_keep" "$p_incon_max_zero_share" "$p_incon_min_distinct" >> "$shots_tmp"
    chosen="$shot"
    break
  done
  [[ -n "$chosen" ]] || echo "bin=$bin window=${win[0]}..${win[-1]} NO_SHOT_SELECTED"
done < <($H windows "$WORK/eligible.txt" "$NBINS")

mv "$sources_tmp" "$RECIPE_DIR/sources.tsv"
mv "$shots_tmp" "$RECIPE_DIR/selected_shots.tsv"
echo "selected_shots=$(($(wc -l < "$RECIPE_DIR/selected_shots.tsv") - 1))"
awk -F'\t' 'NR>1 {n++; b+=$4} END {print "source_objects=" n " source_bytes=" b}' "$RECIPE_DIR/sources.tsv"
echo "[$(date -Is)] discover done"
