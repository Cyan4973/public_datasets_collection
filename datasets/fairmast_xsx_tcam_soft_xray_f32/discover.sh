#!/usr/bin/env bash
# Documents how sources.tsv and selected_shots.tsv were resolved. Uses metadata
# probes (S3 listings, xsx/tcam/.zarray, .zattrs), plus the six column-1 chunks
# (t = 0.14-0.29 s, ~4 MB) of each tried shot for the plasma and live-channel
# checks, plus two small xsx/time chunks per selected shot. It is not part of the
# download/build path. Rerun only to re-pin the selection. Scratch goes to
# DISCOVERY_DIR (default $DATA_DIR/discovery/<id>).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) ;; *) DATA_DIR="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="fairmast_xsx_tcam_soft_xray_f32"
WORK="${DISCOVERY_DIR:-$DATA_DIR/discovery/$DATASET_ID}"
BASE="https://s3.echo.stfc.ac.uk/mast"
H="python3 -I $RECIPE_DIR/scripts/tcam_common.py"

mkdir -p "$WORK/listing" "$WORK/shots"
exec > >(tee "$WORK/discover.latest.log") 2>&1
echo "[$(date -Is)] discover start"

fetch() { curl --globoff -fsS -L --retry 5 --retry-delay 2 --retry-all-errors --max-time 120 -o "$2.part" "$1" && mv "$2.part" "$2"; }
cached() { [[ -s "$2" ]] || fetch "$1" "$2"; }
head16() { [[ -s "$2" ]] || { curl --globoff -fsS -L --retry 5 --retry-delay 2 --retry-all-errors --max-time 60 -r 0-15 -o "$2.part" "$1" && mv "$2.part" "$2"; }; }

# 1. Full shot listing (S3 ListObjectsV2 with delimiter, paginated).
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
echo "listed_shots=$(wc -l < "$WORK/shots.txt") first=$(head -1 "$WORK/shots.txt") last=$(tail -1 "$WORK/shots.txt")"

# 2. xsx/tcam/.zarray for every listed shot in the range (8 parallel curls; 404 -> no_tcam marker).
probe_zarray() {
  local shot="$1" d="$WORK/shots/$1" code
  mkdir -p "$d"
  [[ -e "$d/no_tcam" || -s "$d/tcam.zarray" ]] && return 0
  code="$(curl --globoff -sS -L --retry 5 --retry-delay 2 --retry-all-errors --max-time 60 -o "$d/tcam.zarray.part" \
    -w '%{http_code}' "$BASE/level1/shots/$shot.zarr/xsx/tcam/.zarray" || true)"
  if [[ "$code" == 404 ]]; then : > "$d/no_tcam"; rm -f "$d/tcam.zarray.part"
  elif [[ "$code" == 200 ]]; then mv "$d/tcam.zarray.part" "$d/tcam.zarray"
  else rm -f "$d/tcam.zarray.part"; echo "shot=$shot zarray_http=$code" >&2; fi
  return 0
}
export -f probe_zarray
export WORK BASE
read -r RANGE_LO RANGE_HI < <($H range)
awk -v lo="$RANGE_LO" -v hi="$RANGE_HI" '$1>=lo && $1<hi' "$WORK/shots.txt" > "$WORK/range_shots.txt"
xargs -P 8 -I{} bash -c 'probe_zarray {}' < "$WORK/range_shots.txt"
missing=0
with_tcam=0
: > "$WORK/eligible.txt"
while read -r shot; do
  d="$WORK/shots/$shot"
  if [[ -s "$d/tcam.zarray" ]]; then
    with_tcam=$((with_tcam + 1))
    if $H check-zarray "$d/tcam.zarray" > /dev/null; then echo "$shot" >> "$WORK/eligible.txt"; fi
  elif [[ ! -e "$d/no_tcam" ]]; then
    missing=$((missing + 1))
  fi
done < "$WORK/range_shots.txt"
[[ "$missing" == 0 ]] || { echo "$missing shots have neither tcam/.zarray nor a 404 marker; rerun" >&2; exit 1; }
echo "range=[$RANGE_LO,$RANGE_HI) listed=$(wc -l < "$WORK/range_shots.txt") with_tcam=$with_tcam layout_eligible=$(wc -l < "$WORK/eligible.txt")"

# 3. Split the layout-eligible shots into NBINS windows of equal rank width. In
#    each window take the first shot (ascending) that has the pinned .zattrs, the
#    complete 24-chunk set (out-of-grid leftovers ignored), a plasma signal on
#    core chord 9 in chunk 3.1, and all
#    18 chords live (finite, >= 32 distinct values) in the six column-1 chunks,
#    all 18 chord lattice steps in 4.5e-6..5.1e-6 V in those chunks (one ADC
#    tick-lattice regime; else step_regime_mismatch), and whose 24 pinned chunks
#    all carry a tcam Blosc header (16-byte range GETs).
sources_tmp="$WORK/sources.tsv.tmp"
shots_tmp="$WORK/selected_shots.tsv.tmp"
printf 'kind\tshot\tname\tsize_bytes\tmd5\turl\n' > "$sources_tmp"
printf 'bin\twindow_first\twindow_last\tshot\ttried_in_window\tcore_p2p_v\tprobe_min_distinct\tt_first_s\tdt_s\tt_last_s\tuuid\tignored_out_of_grid_objects\n' > "$shots_tmp"
while read -r bin rest; do
  read -r -a win <<<"$rest"
  chosen=""
  tried=0
  for shot in "${win[@]}"; do
    tried=$((tried + 1))
    d="$WORK/shots/$shot"
    t="$BASE/level1/shots/$shot.zarr/xsx/tcam"
    cached "$BASE/?list-type=2&prefix=level1/shots/$shot.zarr/xsx/tcam/&max-keys=1000" "$d/tcam_listing.xml"
    if ! $H chunks "$shot" "$d/tcam_listing.xml" > "$d/rows.tsv"; then
      echo "shot=$shot incomplete_object_set"
      continue
    fi
    cached "$t/.zattrs" "$d/tcam.zattrs"
    if ! aout="$($H check-attrs "$d/tcam.zattrs")"; then
      echo "shot=$shot $aout"
      continue
    fi
    cached "$t/3.1" "$d/3.1"
    if ! pout="$($H plasma "$d/3.1")"; then
      echo "shot=$shot $pout"
      continue
    fi
    for r in 0 1 2 4 5; do cached "$t/$r.1" "$d/$r.1"; done
    if ! lout="$($H live "$d"/0.1 "$d"/1.1 "$d"/2.1 "$d"/3.1 "$d"/4.1 "$d"/5.1)"; then
      echo "shot=$shot $pout $lout"
      continue
    fi
    # Single ADC tick-lattice regime: every chord's step in [4.5e-6, 5.1e-6] V.
    if ! sout="$($H step "$d"/0.1 "$d"/1.1 "$d"/2.1 "$d"/3.1 "$d"/4.1 "$d"/5.1)"; then
      echo "shot=$shot $sout"
      continue
    fi
    mkdir -p "$d/heads"
    while IFS=$'\t' read -r kind _ name _ _ url; do
      if [[ "$kind" == chunk ]]; then head16 "$url" "$d/heads/$name"; fi
    done < "$d/rows.tsv"
    if ! hout="$($H check-heads "$d/rows.tsv" "$d/heads")"; then
      echo "shot=$shot $hout"
      continue
    fi
    tx="$BASE/level1/shots/$shot.zarr/xsx/time"
    cached "$tx/.zarray" "$d/time.zarray"
    if tlast="$($H time-last "$d/time.zarray")"; then
      cached "$tx/0" "$d/time.0"
      cached "$tx/$tlast" "$d/time.last"
      tfields="$($H time-fields "$d/time.zarray" "$d/time.0" "$d/time.last")"
    else
      tfields="NA	NA	NA"
    fi
    core="${pout#*core_p2p=}"
    mind="${lout#*min_distinct=}"; mind="${mind%% *}"
    echo "shot=$shot SELECTED bin=$bin window=${win[0]}..${win[-1]} tried=$tried $pout $lout $sout time=[$tfields]"
    cat "$d/rows.tsv" >> "$sources_tmp"
    printf '%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\n' "$bin" "${win[0]}" "${win[-1]}" "$shot" "$tried" \
      "$core" "$mind" "$tfields" "$($H attr-fields "$d/tcam.zattrs")" "$($H extras "$shot" "$d/tcam_listing.xml")" >> "$shots_tmp"
    chosen="$shot"
    break
  done
  [[ -n "$chosen" ]] || echo "bin=$bin window=${win[0]}..${win[-1]} NO_SHOT_SELECTED"
done < <($H windows "$WORK/eligible.txt")

mv "$sources_tmp" "$RECIPE_DIR/sources.tsv"
mv "$shots_tmp" "$RECIPE_DIR/selected_shots.tsv"
echo "selected_shots=$(($(wc -l < "$RECIPE_DIR/selected_shots.tsv") - 1))"
awk -F'\t' 'NR>1 {n++; b+=$4} END {print "source_objects=" n " source_bytes=" b}' "$RECIPE_DIR/sources.tsv"
echo "[$(date -Is)] discover done"
