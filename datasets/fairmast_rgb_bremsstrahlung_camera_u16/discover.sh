#!/usr/bin/env bash
# Documents how sources.tsv and selected_shots.tsv were resolved: metadata-only
# probes (S3 listings, rgb/.zattrs, rgb/data/.zarray) plus one ~0.5 MB centre
# chunk per tried shot. Not part of the download/build path; rerun only to
# re-pin the selection.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) ;; *) DATA_DIR="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="fairmast_rgb_bremsstrahlung_camera_u16"
WORK="$DATA_DIR/discovery/$DATASET_ID"
LOG_DIR="$DATA_DIR/logs/$DATASET_ID"
BASE="https://s3.echo.stfc.ac.uk/mast"
H="python3 -I $RECIPE_DIR/scripts/discover_helpers.py"

mkdir -p "$WORK/listing" "$WORK/shots" "$LOG_DIR"
exec > >(tee "$LOG_DIR/discover.latest.log") 2>&1
echo "[$(date -Is)] discover start"

fetch() { curl --globoff -fsS -L --retry 5 --retry-delay 2 --retry-all-errors --max-time 60 -o "$2.part" "$1" && mv "$2.part" "$2"; }
cached() { [[ -s "$2" ]] || fetch "$1" "$2"; }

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

# 2. rgb/.zattrs for every listed shot in the range (8 parallel curls; 404 -> no_rgb marker).
probe_zattrs() {
  local shot="$1" d="$WORK/shots/$1" code
  mkdir -p "$d"
  [[ -e "$d/no_rgb" || -s "$d/rgb.zattrs" ]] && return 0
  code="$(curl --globoff -sS -L --retry 5 --retry-delay 2 --max-time 60 -o "$d/rgb.zattrs.part" \
    -w '%{http_code}' "$BASE/level1/shots/$shot.zarr/rgb/.zattrs" || true)"
  if [[ "$code" == 404 ]]; then : > "$d/no_rgb"; rm -f "$d/rgb.zattrs.part"
  elif [[ "$code" == 200 ]]; then mv "$d/rgb.zattrs.part" "$d/rgb.zattrs"
  else rm -f "$d/rgb.zattrs.part"; echo "shot=$shot zattrs_http=$code" >&2; fi
  return 0
}
export -f probe_zattrs
export WORK BASE
read -r RANGE_LO RANGE_HI < <($H range)
awk -v lo="$RANGE_LO" -v hi="$RANGE_HI" '$1>=lo && $1<hi' "$WORK/shots.txt" > "$WORK/range_shots.txt"
xargs -P 8 -I{} bash -c 'probe_zattrs {}' < "$WORK/range_shots.txt"
missing=0
with_rgb=0
: > "$WORK/eligible.txt"
while read -r shot; do
  d="$WORK/shots/$shot"
  if [[ -s "$d/rgb.zattrs" ]]; then
    with_rgb=$((with_rgb + 1))
    if $H attrs-quiet "$d/rgb.zattrs"; then echo "$shot" >> "$WORK/eligible.txt"; fi
  elif [[ ! -e "$d/no_rgb" ]]; then
    missing=$((missing + 1))
  fi
done < "$WORK/range_shots.txt"
[[ "$missing" == 0 ]] || { echo "$missing shots have neither rgb/.zattrs nor a 404 marker; rerun" >&2; exit 1; }
echo "range=[$RANGE_LO,$RANGE_HI) listed=$(wc -l < "$WORK/range_shots.txt") with_rgb=$with_rgb attr_eligible=$(wc -l < "$WORK/eligible.txt")"

# 3. Split the attribute-eligible shots into NBINS windows of equal rank width; in
#    each window take the first shot (ascending) with the pinned array layout, the
#    complete 64-chunk set, and a lit centre chunk (not a dark/no-plasma movie).
sources_tmp="$WORK/sources.tsv.tmp"
shots_tmp="$WORK/selected_shots.tsv.tmp"
printf 'kind\tshot\tname\tsize_bytes\tmd5\turl\n' > "$sources_tmp"
printf 'bin\twindow_first\twindow_last\tshot\ttried_in_window\tdate_time\tcodex\tlens\tpre_exp\tuuid\n' > "$shots_tmp"
while read -r bin rest; do
  read -r -a win <<<"$rest"
  chosen=""
  tried=0
  for shot in "${win[@]}"; do
    tried=$((tried + 1))
    d="$WORK/shots/$shot"
    cached "$BASE/level1/shots/$shot.zarr/rgb/data/.zarray" "$d/data.zarray"
    if ! zout="$($H check-zarray "$d/data.zarray")"; then
      echo "shot=$shot $zout"
      continue
    fi
    cached "$BASE/?list-type=2&prefix=level1/shots/$shot.zarr/rgb/&max-keys=1000" "$d/rgb_listing.xml"
    if ! $H chunks "$shot" "$d/rgb_listing.xml" > "$d/rows.tsv"; then
      echo "shot=$shot incomplete_chunk_set"
      continue
    fi
    cached "$BASE/level1/shots/$shot.zarr/rgb/data/1.1.1" "$d/centre_1.1.1"
    if ! pout="$($H probe "$d/centre_1.1.1")"; then
      echo "shot=$shot $pout"
      continue
    fi
    echo "shot=$shot SELECTED bin=$bin window=${win[0]}..${win[-1]} $pout"
    cat "$d/rows.tsv" >> "$sources_tmp"
    printf '%s\t%s\t%s\t%s\t%s\t%s\n' "$bin" "${win[0]}" "${win[-1]}" "$shot" "$tried" \
      "$($H attr-fields "$d/rgb.zattrs")" >> "$shots_tmp"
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
