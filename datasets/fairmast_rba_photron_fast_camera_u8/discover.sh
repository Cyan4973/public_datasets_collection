#!/usr/bin/env bash
# Documents how sources.tsv and selected_shots.tsv were resolved: metadata-only
# probes (S3 listings, rba/.zattrs for every listed shot, rba/data/.zarray) plus
# one centre chunk (~0.4 MB) per attribute-eligible shot. Not part of the
# download/build path; rerun only to re-pin the selection. Writes its cache under
# $DATA_DIR/discovery/<id>/ (point DATA_DIR at scratch to keep it out of .data).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) ;; *) DATA_DIR="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="fairmast_rba_photron_fast_camera_u8"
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

# 2. rba/.zattrs for every listed shot (6 parallel curls; 404 -> no_rba marker;
#    the proxy answers 503 under heavier parallelism, so failures are retried in passes).
probe_zattrs() {
  local shot="$1" d="$WORK/shots/$1" code
  mkdir -p "$d"
  [[ -e "$d/no_rba" || -s "$d/rba.zattrs" ]] && return 0
  code="$(curl --globoff -sS -L --retry 5 --retry-delay 2 --retry-all-errors --max-time 60 \
    -o "$d/rba.zattrs.part" -w '%{http_code}' "$BASE/level1/shots/$shot.zarr/rba/.zattrs" || true)"
  if [[ "$code" == 404 ]]; then : > "$d/no_rba"; rm -f "$d/rba.zattrs.part"
  elif [[ "$code" == 200 ]]; then mv "$d/rba.zattrs.part" "$d/rba.zattrs"
  else rm -f "$d/rba.zattrs.part"; echo "shot=$shot zattrs_http=$code" >&2; fi
  return 0
}
export -f probe_zattrs
export WORK BASE
for pass in 1 2 3; do
  xargs -P 6 -I{} bash -c 'probe_zattrs {}' < "$WORK/shots.txt"
done
missing=0
with_rba=0
: > "$WORK/eligible.txt"
while read -r shot; do
  d="$WORK/shots/$shot"
  if [[ -s "$d/rba.zattrs" ]]; then
    with_rba=$((with_rba + 1))
    if $H attrs-quiet "$d/rba.zattrs"; then echo "$shot" >> "$WORK/eligible.txt"; fi
  elif [[ ! -e "$d/no_rba" ]]; then
    missing=$((missing + 1))
  fi
done < "$WORK/shots.txt"
[[ "$missing" == 0 ]] || { echo "$missing shots have neither rba/.zattrs nor a 404 marker; rerun" >&2; exit 1; }
echo "listed=$(wc -l < "$WORK/shots.txt") with_rba=$with_rba attr_eligible=$(wc -l < "$WORK/eligible.txt")"
echo "most common rba configurations (count, depth, gain, view, exposure_us, frame HxW):"
$H config-table "$WORK/shots"

# 3. Every attribute-eligible shot is taken if its rba/data/.zarray is |u1 C-order
#    Blosc/LZ4 with shape == attrs shape, every chunk of its grid is listed, and its
#    centre chunk is lit (rejects no-plasma movies at ~0.5 DN, mostly zeros) and
#    coherent (mean row-neighbour difference <= 6 DN; rejects the garbled speckle
#    movie of shot 29017, 24.6 DN vs 1.25-1.81 DN for the selected shots).
sources_tmp="$WORK/sources.tsv.tmp"
shots_tmp="$WORK/selected_shots.tsv.tmp"
printf 'kind\tshot\tname\tsize_bytes\tmd5\turl\n' > "$sources_tmp"
printf 'shot\tn_frames\tchunks\tgrid\tdate_time\tcodex\tuuid\tcentre_probe\n' > "$shots_tmp"
while read -r shot; do
  d="$WORK/shots/$shot"
  cached "$BASE/level1/shots/$shot.zarr/rba/data/.zarray" "$d/data.zarray"
  if ! zout="$($H check-zarray "$d/data.zarray" "$d/rba.zattrs")"; then
    echo "shot=$shot $zout"
    continue
  fi
  cached "$BASE/?list-type=2&prefix=level1/shots/$shot.zarr/rba/&max-keys=1000" "$d/rba_listing.xml"
  if ! $H chunks "$shot" "$d/rba_listing.xml" "$d/data.zarray" > "$d/rows.tsv"; then
    echo "shot=$shot incomplete_chunk_set"
    continue
  fi
  read -r chunks grid centre < <($H zarray-fields "$d/data.zarray")
  cached "$BASE/level1/shots/$shot.zarr/rba/data/$centre" "$d/centre_$centre"
  if ! pout="$($H probe "$d/centre_$centre" "${chunks##*,}")"; then
    echo "shot=$shot centre=$centre $pout SKIPPED"
    continue
  fi
  echo "shot=$shot SELECTED chunks=$chunks grid=$grid centre=$centre $pout"
  cat "$d/rows.tsv" >> "$sources_tmp"
  IFS=$'\t' read -r nf dt codex uuid < <($H attr-fields "$d/rba.zattrs")
  printf '%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\n' "$shot" "$nf" "$chunks" "$grid" "$dt" "$codex" "$uuid" \
    "${pout// /;}" >> "$shots_tmp"
done < "$WORK/eligible.txt"

mv "$sources_tmp" "$RECIPE_DIR/sources.tsv"
mv "$shots_tmp" "$RECIPE_DIR/selected_shots.tsv"
echo "selected_shots=$(($(wc -l < "$RECIPE_DIR/selected_shots.tsv") - 1))"
awk -F'\t' 'NR>1 {n++; b+=$4} END {print "source_objects=" n " source_bytes=" b}' "$RECIPE_DIR/sources.tsv"
awk -F'\t' 'NR>1 {f+=$2} END {print "primary_bytes=" f*256*512}' "$RECIPE_DIR/selected_shots.tsv"
echo "[$(date -Is)] discover done"
