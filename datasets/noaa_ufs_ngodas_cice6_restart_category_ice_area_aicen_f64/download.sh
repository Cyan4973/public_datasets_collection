#!/usr/bin/env bash
# Fetch bounded DEFLATE prefixes of the 116 monthly CICE6 restart members
# (YYYYMM0112/ctrl/iced.YYYY-MM-01-43200.nc) from the ten NG-GODAS 1-degree
# 3DVar yearly restart archives on NOAA NODD (s3://noaa-ufs-rnrmarine-pds,
# anonymous HTTPS), without fetching the 7.1-7.8 GB archives.
#
# 1. For each archive: 64 KiB suffix range GET; the 206 Content-Range total
#    and ETag must equal zip_archives.tsv; parse the ZIP64 EOCD and the
#    central directory, whose SHA-256 must equal the pin.
# 2. Re-derive the member selection (regular monthly 3DVar cycle iced files
#    only; no _save / _save_noda / off-cycle restarts, no cice.res.nc,
#    MOM.res.nc or DATM restarts) and require byte equality with the pinned
#    zip_archives.tsv and members.tsv.
# 3. For each member: range-GET the local header plus an initial 7 MiB of
#    the DEFLATE stream (manual resumable chunks: each attempt continues at
#    the current .part size), inflate with raw zlib up to begin+vsize of
#    aicen (both read from the member's own CDF-1/CDF-2 header), and validate
#    local-header name/method, netCDF magic, dims ni=360 nj=320 ncat=5, aicen
#    (ncat,nj,ni) NC_DOUBLE vsize 4,608,000, global attrs month/mday=1/
#    sec=43200, values in [0,1] without NaN, category sums <= 1, non-zero
#    fraction in [0.08,0.30], >= 20,000 distinct values. If the prefix ends
#    before aicen does, extend it by 2 MiB and retry (bounded by the member's
#    compressed size).
# Re-runs keep validated prefixes, resume .part files, and delete prefixes
# that are no longer in the pinned selection. FORCE_DOWNLOAD=1 starts over.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="noaa_ufs_ngodas_cice6_restart_category_ice_area_aicen_f64"
BASE_URL="https://noaa-ufs-rnrmarine-pds.s3.amazonaws.com/ng-godas-1deg/3dvar/rst"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
TAIL_DIR="$DOWNLOAD_DIR/zip_tails"
PREFIX_DIR="$DOWNLOAD_DIR/prefixes"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
TOOL="$RECIPE_DIR/scripts/cice_tool.py"
ARCHIVES="$RECIPE_DIR/zip_archives.tsv"
MEMBERS="$RECIPE_DIR/members.tsv"
EXPECTED_MEMBERS=116
INITIAL_PREFIX=$((7 * 1024 * 1024))
PREFIX_STEP=$((2 * 1024 * 1024))
TAIL_BYTES=65536
CURL_OPTS=(-fsS -L --retry 10 --retry-delay 5 --retry-connrefused --speed-limit 1024 --speed-time 120 --connect-timeout 60)

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

if [ "${FORCE_DOWNLOAD:-0}" = "1" ]; then
  rm -rf "$TAIL_DIR" "$PREFIX_DIR"
fi
mkdir -p "$TAIL_DIR" "$PREFIX_DIR"

# Liveness: one-byte range GET.
curl "${CURL_OPTS[@]}" -r 0-0 -o /dev/null "$BASE_URL/2010.zip"

# 1-2. Archive tails, central directories, selection.
: > "$TAIL_DIR/derived_zip_archives.tsv"
: > "$TAIL_DIR/derived_members.tsv"
head -n 1 "$ARCHIVES" > "$TAIL_DIR/derived_zip_archives.tsv"
head -n 1 "$MEMBERS" > "$TAIL_DIR/derived_members.tsv"
for year in $(tail -n +2 "$ARCHIVES" | cut -f1); do
  curl "${CURL_OPTS[@]}" -r "-$TAIL_BYTES" -D "$TAIL_DIR/$year.headers" -o "$TAIL_DIR/$year.tail" "$BASE_URL/$year.zip"
  python3 -I "$TOOL" check-tail --year "$year" --tail "$TAIL_DIR/$year.tail" --headers "$TAIL_DIR/$year.headers" \
    --archives "$ARCHIVES" --archives-out "$TAIL_DIR/derived_zip_archives.tsv" \
    --members-out "$TAIL_DIR/derived_members.tsv"
done
python3 -I "$TOOL" compare --derived-archives "$TAIL_DIR/derived_zip_archives.tsv" --archives "$ARCHIVES" \
  --derived-members "$TAIL_DIR/derived_members.tsv" --members "$MEMBERS"

# Prune prefixes outside the pinned selection.
python3 -I "$TOOL" plan --archives "$ARCHIVES" --members "$MEMBERS" > "$TAIL_DIR/plan.tsv"
find "$PREFIX_DIR" -type f -name '*.zprefix' | while read -r f; do
  base="$(basename "$f" .zprefix)"
  if ! cut -f3 "$TAIL_DIR/plan.tsv" | grep -qx "[0-9]*/ctrl/$base"; then
    echo "prune $f (not in pinned selection)"
    rm -f "$f"
  fi
done

fetch_to_size() { # url year start_offset want_bytes part_file
  local url="$1" year="$2" start="$3" want="$4" part="$5"
  local have s e
  touch "$part"
  while :; do
    have="$(stat -c %s "$part")"
    [ "$have" -ge "$want" ] && break
    s=$((start + have)); e=$((start + want - 1))
    rm -f "$part.chunk" "$part.hdr"
    curl "${CURL_OPTS[@]}" -r "$s-$e" -D "$part.hdr" -o "$part.chunk" "$url"
    python3 -I "$TOOL" check-range --archives "$ARCHIVES" --year "$year" --headers "$part.hdr" --start "$s"
    if [ ! -s "$part.chunk" ]; then
      echo "FATAL: empty range body $s-$e for $url" >&2
      exit 1
    fi
    cat "$part.chunk" >> "$part"
    rm -f "$part.chunk" "$part.hdr"
  done
}

# 3. Member prefixes.
fetched=0
cached=0
extended=0
while IFS=$'\t' read -r year _month member lho cap; do
  mkdir -p "$PREFIX_DIR/$year"
  final="$PREFIX_DIR/$year/$(basename "$member").zprefix"
  part="$final.part"
  if [ -s "$final" ]; then
    if python3 -I "$TOOL" check-prefix --members "$MEMBERS" --member "$member" --prefix "$final" >/dev/null; then
      cached=$((cached + 1))
      continue
    fi
    echo "cached prefix $final failed validation; refetching"
    rm -f "$final"
  fi
  want=$INITIAL_PREFIX
  if [ -s "$part" ] && [ "$(stat -c %s "$part")" -gt "$want" ]; then
    want="$(stat -c %s "$part")"
  fi
  [ "$want" -gt "$cap" ] && want=$cap
  while :; do
    fetch_to_size "$BASE_URL/$year.zip" "$year" "$lho" "$want" "$part"
    set +e
    python3 -I "$TOOL" check-prefix --members "$MEMBERS" --member "$member" --prefix "$part"
    rc=$?
    set -e
    if [ "$rc" = 0 ]; then
      break
    elif [ "$rc" = 10 ] && [ "$want" -lt "$cap" ]; then
      want=$((want + PREFIX_STEP))
      [ "$want" -gt "$cap" ] && want=$cap
      extended=$((extended + 1))
      echo "extend $member to $want bytes"
    else
      echo "FATAL: prefix validation failed for $member (rc=$rc)" >&2
      exit 1
    fi
  done
  mv -f "$part" "$final"
  fetched=$((fetched + 1))
done < "$TAIL_DIR/plan.tsv"
echo "members fetched=$fetched cached=$cached extensions=$extended"

count="$(find "$PREFIX_DIR" -type f -name '*.zprefix' | wc -l | tr -d ' ')"
if [ "$count" != "$EXPECTED_MEMBERS" ]; then
  echo "FATAL: expected $EXPECTED_MEMBERS member prefixes, found $count" >&2
  exit 1
fi
du -sb "$DOWNLOAD_DIR" | awk '{print "download_dir_bytes=" $1}'
echo "[$(date -Is)] download done dataset=$DATASET_ID"
