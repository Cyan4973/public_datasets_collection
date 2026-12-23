#!/usr/bin/env bash
# Documents how sources.tsv and selected_shots.tsv were resolved. Not part of
# the download/build path; rerun only to re-pin the selection.
#
# Network use: the S3 shot listing, xmo/omaha_1lz/.zarray for every listed shot
# in [RANGE_LO, RANGE_HI) (~3,500 small GETs, 404 = no xmo), and per tried shot
# the coil/time/plasma-current prefix listings, .zattrs, xmo/time/.zarray, two
# xmo/time chunks (~45 KB each), amc/plasma_current .zarray/.zattrs/chunk 0
# (~105 KB, plasma check), and coil chunk 0 plus the largest listed coil chunk
# (~0.3-0.4 MB each; channel-health baseline and lattice probe). Scratch goes to
# DISCOVERY_DIR (default $DATA_DIR/discovery/<id>).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) ;; *) DATA_DIR="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="fairmast_xmo_omaha_mirnov_coil_adc_codes_i16"
WORK="${DISCOVERY_DIR:-$DATA_DIR/discovery/$DATASET_ID}"
BASE="https://s3.echo.stfc.ac.uk/mast"
H="python3 -I $RECIPE_DIR/scripts/xmo_common.py"

mkdir -p "$WORK/listing" "$WORK/shots"
exec > >(tee "$WORK/discover.latest.log") 2>&1
echo "[$(date -Is)] discover start"

fetch() { curl --globoff -fsS -L --retry 5 --retry-delay 2 --retry-all-errors --max-time 120 -o "$2.part" "$1" && mv "$2.part" "$2"; }
cached() { [[ -s "$2" ]] || fetch "$1" "$2"; }

# 1. Full shot listing (S3 ListObjectsV2 with delimiter, paginated).
if [[ ! -s "$WORK/shots.txt" ]]; then
  rm -f "$WORK"/listing/page_*.xml
  cursor=""
  page=0
  while :; do
    url="$BASE/?list-type=2&delimiter=/&prefix=level1/shots/&max-keys=1000"
    if [[ -n "$cursor" ]]; then
      url="$url&continuation-token=$(python3 -I -c 'import sys,urllib.parse;print(urllib.parse.quote(sys.argv[1],safe=""))' "$cursor")"
    fi
    fetch "$url" "$WORK/listing/page_$(printf %03d "$page").xml"
    cursor="$($H token "$WORK/listing/page_$(printf %03d "$page").xml")"
    page=$((page + 1))
    [[ -n "$cursor" ]] || break
  done
  $H shots "$WORK"/listing/page_*.xml > "$WORK/shots.txt"
fi
echo "listed_shots=$(wc -l < "$WORK/shots.txt") first=$(head -1 "$WORK/shots.txt") last=$(tail -1 "$WORK/shots.txt")"

# 2. xmo/omaha_1lz/.zarray for every listed shot in the range (16 parallel
#    curls; 404 -> no_xmo marker; other failures are retried on rerun).
probe_zarray() {
  local shot="$1" d="$WORK/shots/$1" code
  mkdir -p "$d"
  [[ -e "$d/no_xmo" || -s "$d/coil.zarray" ]] && return 0
  code="$(curl --globoff -sS -L --retry 5 --retry-delay 2 --retry-all-errors --max-time 60 -o "$d/coil.zarray.part" \
    -w '%{http_code}' "$BASE/level1/shots/$shot.zarr/xmo/omaha_1lz/.zarray" || true)"
  if [[ "$code" == 404 ]]; then : > "$d/no_xmo"; rm -f "$d/coil.zarray.part"
  elif [[ "$code" == 200 ]]; then mv "$d/coil.zarray.part" "$d/coil.zarray"
  else rm -f "$d/coil.zarray.part"; echo "shot=$shot zarray_http=$code" >&2; fi
  return 0
}
export -f probe_zarray
export WORK BASE
read -r RANGE_LO RANGE_HI < <($H range)
awk -v lo="$RANGE_LO" -v hi="$RANGE_HI" '$1>=lo && $1<hi' "$WORK/shots.txt" > "$WORK/range_shots.txt"
for attempt in 1 2 3; do
  xargs -P 16 -I{} bash -c 'probe_zarray {}' < "$WORK/range_shots.txt"
done
read -r with_xmo missing < <($H classify "$WORK/range_shots.txt" "$WORK/shots" "$WORK/eligible.txt" "$WORK/ineligible_layouts.txt")
[[ "$missing" == 0 ]] || { echo "$missing shots have neither omaha_1lz/.zarray nor a 404 marker; rerun" >&2; exit 1; }
echo "range=[$RANGE_LO,$RANGE_HI) listed=$(wc -l < "$WORK/range_shots.txt") with_xmo_omaha_1lz=$with_xmo layout_eligible=$(wc -l < "$WORK/eligible.txt") (1.2M-2.0M values, <f4, 16 blosc-lz4 chunks)"
awk '{print $1}' "$WORK/eligible.txt" > "$WORK/eligible_shots.txt"

# 3. Split the layout-eligible shots into NBINS windows of equal rank width. In
#    each window take the first shot (ascending) that has: the complete coil
#    object set (.zarray, .zattrs, chunks 0-15; .zmetadata tolerated), the pinned
#    .zattrs, an xmo/time axis at exactly dt = 0.5 us (2 MHz), PLASMA PRESENT
#    (amc/plasma_current exists with .zarray/.zattrs/chunk 0 as pinned and max
#    finite Ip >= 100 kA), and whose largest listed coil chunk passes the probe:
#    all values on the calibration lattice (step within 1e-6 of the rail gain,
#    phase 0.63482, residual <= 1e-3 step, rails mapping to -8192/+8191,
#    bijective), >= 100 distinct values (a degeneracy floor only, not a plasma
#    test), and CHANNEL HEALTH: the probe chunk's median code and the median
#    code of the first 20,000 samples (coil chunk 0) both within +/-500.
# Windows are independent: each is resolved by select_window (8 in parallel),
# which writes $WORK/win/<bin>.{log,rows,shot}; results are merged in bin order.
select_window() {
  local bin="$1"; shift
  local win=("$@") chosen="" tried=0 out="$WORK/win/$bin"
  : > "$out.log"; rm -f "$out.rows" "$out.shot"
  for shot in "${win[@]}"; do
    tried=$((tried + 1))
    local d="$WORK/shots/$shot" n c tx ip aout tlast tfields big pout pdist pbase ipmax uuid
    n="$(awk -v s="$shot" '$1==s {print $2}' "$WORK/eligible.txt")"
    c="$BASE/level1/shots/$shot.zarr/xmo/omaha_1lz"
    tx="$BASE/level1/shots/$shot.zarr/xmo/time"
    ip="$BASE/level1/shots/$shot.zarr/amc/plasma_current"
    cached "$BASE/?list-type=2&prefix=level1/shots/$shot.zarr/xmo/omaha_1lz/&max-keys=1000" "$d/coil_listing.xml" || { echo "shot=$shot FETCH_ERROR" >> "$out.log"; return 0; }
    if ! $H objects "$shot" "$d/coil_listing.xml" > "$d/rows.tsv"; then
      echo "shot=$shot incomplete_object_set" >> "$out.log"; continue
    fi
    cached "$c/.zattrs" "$d/coil.zattrs" || { echo "shot=$shot FETCH_ERROR" >> "$out.log"; return 0; }
    if ! aout="$($H check-attrs "$d/coil.zattrs" "$shot" "$n")"; then
      echo "shot=$shot $aout" >> "$out.log"; continue
    fi
    cached "$tx/.zarray" "$d/time.zarray" || { echo "shot=$shot FETCH_ERROR" >> "$out.log"; return 0; }
    cached "$BASE/?list-type=2&prefix=level1/shots/$shot.zarr/xmo/time/&max-keys=1000" "$d/time_listing.xml" || { echo "shot=$shot FETCH_ERROR" >> "$out.log"; return 0; }
    if ! $H time-objects "$shot" "$d/time_listing.xml" "$d/time.zarray" > "$d/time_rows.tsv"; then
      echo "shot=$shot time_objects_mismatch" >> "$out.log"; continue
    fi
    tlast="$(awk -F'\t' '$1=="time_chunk" {n=$3} END {print n}' "$d/time_rows.tsv")"
    cached "$tx/0" "$d/time.0" || { echo "shot=$shot FETCH_ERROR" >> "$out.log"; return 0; }
    cached "$tx/$tlast" "$d/time.last" || { echo "shot=$shot FETCH_ERROR" >> "$out.log"; return 0; }
    if ! tfields="$($H time-check "$d/time.zarray" "$d/time.0" "$d/time.last" "$n")"; then
      echo "shot=$shot npts=$n $tfields" >> "$out.log"; continue
    fi
    cached "$BASE/?list-type=2&prefix=level1/shots/$shot.zarr/amc/plasma_current/&max-keys=1000" "$d/ip_listing.xml" || { echo "shot=$shot FETCH_ERROR" >> "$out.log"; return 0; }
    if ! $H ip-objects "$shot" "$d/ip_listing.xml" > "$d/ip_rows.tsv" 2>/dev/null; then
      echo "shot=$shot no_plasma_current_signal" >> "$out.log"; continue
    fi
    cached "$ip/.zarray" "$d/ip.zarray" || { echo "shot=$shot FETCH_ERROR" >> "$out.log"; return 0; }
    cached "$ip/.zattrs" "$d/ip.zattrs" || { echo "shot=$shot FETCH_ERROR" >> "$out.log"; return 0; }
    cached "$ip/0" "$d/ip.0" || { echo "shot=$shot FETCH_ERROR" >> "$out.log"; return 0; }
    if ! ipmax="$($H ip-check "$d/ip.zarray" "$d/ip.zattrs" "$d/ip.0" "$shot")"; then
      echo "shot=$shot $ipmax" >> "$out.log"; continue
    fi
    big="$($H biggest "$d/rows.tsv")"
    cached "$c/0" "$d/coil.0" || { echo "shot=$shot FETCH_ERROR" >> "$out.log"; return 0; }
    cached "$c/$big" "$d/probe.$big" || { echo "shot=$shot FETCH_ERROR" >> "$out.log"; return 0; }
    if ! pout="$($H probe "$d/probe.$big" "$n" "$d/coil.0")"; then
      echo "shot=$shot npts=$n ip_max_ka=$ipmax probe_chunk=$big $pout" >> "$out.log"; continue
    fi
    pdist="${pout#*distinct=}"; pdist="${pdist%% *}"
    pbase="${pout#*baseline_median=}"; pbase="${pbase%% *}"
    uuid="$(python3 -I -c 'import json,sys;print(json.load(open(sys.argv[1]))["uuid"])' "$d/coil.zattrs")"
    echo "shot=$shot SELECTED bin=$bin window=${win[0]}..${win[-1]} tried=$tried npts=$n ip_max_ka=$ipmax probe_chunk=$big $pout time=[$tfields]" >> "$out.log"
    cat "$d/rows.tsv" "$d/time_rows.tsv" "$d/ip_rows.tsv" > "$out.rows"
    printf '%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\n' "$bin" "${win[0]}" "${win[-1]}" "$shot" "$tried" \
      "$n" "$big" "$pdist" "$pbase" "$ipmax" "$tfields" "$uuid" > "$out.shot"
    chosen="$shot"
    break
  done
  [[ -n "$chosen" ]] || echo "bin=$bin window=${win[0]}..${win[-1]} NO_SHOT_SELECTED" >> "$out.log"
  return 0
}
export -f select_window fetch cached
export H
mkdir -p "$WORK/win"
$H windows "$WORK/eligible_shots.txt" > "$WORK/windows.txt"
xargs -P 8 -L 1 bash -c 'select_window "$@"' _ < "$WORK/windows.txt"

sources_tmp="$WORK/sources.tsv.tmp"
shots_tmp="$WORK/selected_shots.tsv.tmp"
printf 'kind\tshot\tname\tsize_bytes\tmd5\turl\n' > "$sources_tmp"
printf 'bin\twindow_first\twindow_last\tshot\ttried_in_window\tnpts\tprobe_chunk\tprobe_distinct\tbaseline_median_code\tip_max_ka\tt_first_s\tdt_s\tt_last_s\tuuid\n' > "$shots_tmp"
if grep -l FETCH_ERROR "$WORK"/win/*.log; then
  echo "transient fetch errors in the windows above; rerun discover.sh (cached objects are reused)" >&2
  exit 1
fi
while read -r bin _; do
  cat "$WORK/win/$bin.log"
  if [[ -s "$WORK/win/$bin.shot" ]]; then
    cat "$WORK/win/$bin.rows" >> "$sources_tmp"
    cat "$WORK/win/$bin.shot" >> "$shots_tmp"
  fi
done < "$WORK/windows.txt"

mv "$sources_tmp" "$RECIPE_DIR/sources.tsv"
mv "$shots_tmp" "$RECIPE_DIR/selected_shots.tsv"
echo "selected_shots=$(($(wc -l < "$RECIPE_DIR/selected_shots.tsv") - 1))"
awk -F'\t' 'NR>1 {n++; b+=$4} END {print "source_objects=" n " source_bytes=" b}' "$RECIPE_DIR/sources.tsv"
echo "[$(date -Is)] discover done"
