#!/usr/bin/env bash
# Download one forward-flow .flo5 member per selected Spring scene by HTTP
# range requests against the official DaRUS file train_flow_FW_left.zip
# (datafile 199011, 47,214,992,751 bytes, zip64, deflated members); the whole
# archive is never fetched.
#
# Every request goes to https://darus.uni-stuttgart.de/api/access/datafile/199011
# with a Range header and --location: DaRUS answers 303 with a presigned S3
# URL (it expires and refuses HEAD), so the redirect is re-resolved on every
# request and never cached.
#
#   0. DaRUS dataset metadata JSON (license CC BY 4.0, file id/size/MD5) and the
#      spring-benchmark.org home page (Blender Studio CC BY statement).
#   1. last 128 KiB of the zip -> EOCD + zip64 locator/record -> central
#      directory extent (pinned: offset 47,214,328,192, 664,461 bytes, 4963
#      entries); the 206 Content-Range total must equal the pinned zip size.
#   2. the central directory (sha256-pinned); scripts/selection.py re-derives
#      the 25-scene selection from it and must reproduce sources.tsv exactly.
#   3. per scene: local header + 1 KiB slack + compressed member bytes; the
#      local header's own name/extra lengths locate the data, the member is
#      raw-inflated (wbits -15), its size and CRC-32 must match the pinned
#      values, and it must decode as HDF5 `flow` = float16[2160, 3840, 2].
#   Only the inflated .flo5 (3-17.6 MB) and a JSON sidecar are kept; scratch
#   is deleted. Re-runs skip members whose file + sidecar already validate.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="darus_spring_flow_fw_left_f16"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
MEMBER_DIR="$DOWNLOAD_DIR/members"
UPSTREAM_DIR="$DOWNLOAD_DIR/upstream"
SCRATCH="$DOWNLOAD_DIR/scratch"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"

DARUS_API="https://darus.uni-stuttgart.de/api/datasets/:persistentId/?persistentId=doi:10.18419/darus-3376"
ZIP_URL="https://darus.uni-stuttgart.de/api/access/datafile/199011"
SITE_URL="https://spring-benchmark.org/"
ZIP_SIZE=47214992751
CD_OFFSET=47214328192
CD_SIZE=664461
CD_ENTRIES=4963
CD_SHA256="34b766317004eb081f56a65f5c08cb37df2482e39697a89bfecd723f1238f35c"
ZIP_ETAG='"0ba29b3ee0f73403e47703a4d3e062d4-9006"'
EXPECTED_SCENES=25
TAIL_BYTES=131072
LOCAL_SLACK=1024
UA="openzl-public-datasets/1.0 ($DATASET_ID)"
export PYTHONDONTWRITEBYTECODE=1

mkdir -p "$MEMBER_DIR" "$UPSTREAM_DIR" "$SCRATCH" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

CURL=(curl --globoff --fail --silent --show-error --location --retry 10 --retry-delay 5
      --retry-all-errors --connect-timeout 30 --speed-limit 1024 --speed-time 120 --user-agent "$UA")

# range_get START END OUT: bytes [START, END] of the zip via a fresh DaRUS
# redirect; the final response must be a 206 for exactly that range of a
# file of the pinned size, and the body must have the exact length.
range_get() {
  local start="$1" end="$2" out="$3" attempt cr
  local want=$((end - start + 1))
  for attempt in 1 2 3 4 5; do
    rm -f "$out" "$out.hdr"
    if "${CURL[@]}" --range "$start-$end" --dump-header "$out.hdr" --output "$out" "$ZIP_URL"; then
      cr="$(tr -d '\r' < "$out.hdr" | awk 'tolower($1)=="content-range:"{v=$2" "$3} END{print v}')"
      if [[ "$cr" != "bytes $start-$end/$ZIP_SIZE" ]]; then
        echo "content-range mismatch attempt=$attempt range=$start-$end got='$cr'" >&2
      elif [[ "$(stat -c %s "$out")" != "$want" ]]; then
        echo "range length mismatch attempt=$attempt range=$start-$end got=$(stat -c %s "$out") want=$want" >&2
      else
        return 0
      fi
    else
      echo "range curl failed attempt=$attempt range=$start-$end" >&2
    fi
    sleep $((attempt * 5))
  done
  echo "FATAL: could not fetch range $start-$end of $ZIP_URL" >&2
  return 1
}

# ------------------------------------------------------------ license evidence
"${CURL[@]}" --max-time 120 --max-filesize 2000000 --output "$UPSTREAM_DIR/darus_dataset.json.part" "$DARUS_API"
python3 -I "$RECIPE_DIR/scripts/check_darus.py" "$UPSTREAM_DIR/darus_dataset.json.part"
mv "$UPSTREAM_DIR/darus_dataset.json.part" "$UPSTREAM_DIR/darus_dataset.json"

if "${CURL[@]}" --max-time 120 --max-filesize 2000000 --output "$UPSTREAM_DIR/spring_benchmark_index.html" "$SITE_URL" \
   && grep -q 'The Spring movie assets by Blender Foundation are licensed under' "$UPSTREAM_DIR/spring_benchmark_index.html"; then
  echo "spring-benchmark.org states: The Spring movie assets by Blender Foundation are licensed under CC BY 4.0"
else
  echo "WARNING: spring-benchmark.org Blender CC BY statement not found (dataset license is taken from DaRUS)" >&2
fi

# ------------------------------------------------------------ central directory
header="scene_id	frame_id	scene_frame_count	member_name	local_header_offset	compressed_size	uncompressed_size	crc32"
[[ "$(head -n 1 "$RECIPE_DIR/sources.tsv")" == "$header" ]] || { echo "FATAL: sources.tsv header changed" >&2; exit 1; }

CD="$UPSTREAM_DIR/central_directory.bin"
if [[ -f "$CD" ]] && echo "$CD_SHA256  $CD" | sha256sum -c --status -; then
  echo "central directory already present (sha256 ok)"
else
  tail_start=$((ZIP_SIZE - TAIL_BYTES))
  range_get "$tail_start" "$((ZIP_SIZE - 1))" "$SCRATCH/tail.bin"
  etag="$(tr -d '\r' < "$SCRATCH/tail.bin.hdr" | awk 'tolower($1)=="etag:"{v=$2} END{print v}')"
  [[ "$etag" == "$ZIP_ETAG" ]] || echo "WARNING: S3 ETag $etag != pinned $ZIP_ETAG (content is checked via the CD sha256)" >&2
  res="$(python3 -I "$RECIPE_DIR/scripts/spring_zip.py" eocd "$SCRATCH/tail.bin" "$tail_start" "$ZIP_SIZE")"
  read -r cd_off cd_size n_entries <<< "$res"
  if [[ "$cd_off $cd_size $n_entries" != "$CD_OFFSET $CD_SIZE $CD_ENTRIES" ]]; then
    echo "FATAL: EOCD gives CD offset/size/entries $cd_off $cd_size $n_entries, pinned $CD_OFFSET $CD_SIZE $CD_ENTRIES" >&2
    exit 1
  fi
  if (( cd_off >= tail_start )); then
    python3 -I "$RECIPE_DIR/scripts/spring_zip.py" slice "$SCRATCH/tail.bin" "$((cd_off - tail_start))" "$cd_size" "$SCRATCH/cd.bin"
  else
    range_get "$cd_off" "$((cd_off + cd_size - 1))" "$SCRATCH/cd.bin"
  fi
  if ! echo "$CD_SHA256  $SCRATCH/cd.bin" | sha256sum -c --status -; then
    echo "FATAL: central directory sha256 $(sha256sum "$SCRATCH/cd.bin" | cut -c1-64) != pinned $CD_SHA256" >&2
    exit 1
  fi
  mv "$SCRATCH/cd.bin" "$CD"
  echo "central directory ok: $CD_ENTRIES entries, $CD_SIZE bytes, sha256 $CD_SHA256"
fi
python3 -I "$RECIPE_DIR/scripts/selection.py" "$CD" > "$SCRATCH/selection.tsv"
if ! diff -q "$RECIPE_DIR/sources.tsv" "$SCRATCH/selection.tsv" >/dev/null; then
  echo "FATAL: selection re-derived from the central directory differs from sources.tsv" >&2
  exit 1
fi
echo "selection ok: sources.tsv matches the rule applied to the central directory"

# ------------------------------------------------------------ member extraction
count=0; fetched=0; reused=0; kept_bytes=0; wire_bytes=0
while IFS=$'\t' read -r -u 3 scene frame _nframes member loc_off csize usize crc; do
  [[ "$scene" == "scene_id" ]] && continue
  [[ "$scene" =~ ^[0-9]{4}$ && "$frame" =~ ^[0-9]{4}$ && "$member" == "spring/train/$scene/flow_FW_left/flow_FW_left_$frame.flo5" ]] || {
    echo "FATAL: malformed sources.tsv row: $scene $frame $member" >&2; exit 1; }
  base="$scene.flow_FW_left_$frame"
  out="$MEMBER_DIR/$base.flo5"
  side="$MEMBER_DIR/$base.json"
  count=$((count + 1))
  if [[ -f "$out" && -f "$side" ]] && python3 -I "$RECIPE_DIR/scripts/member.py" check "$out" "$side" "$RECIPE_DIR/sources.tsv" "$scene"; then
    reused=$((reused + 1))
    kept_bytes=$((kept_bytes + $(stat -c %s "$out")))
    continue
  fi
  rm -f "$out" "$side"
  work="$SCRATCH/$scene"
  rm -rf "$work"; mkdir -p "$work"
  slab_end=$((loc_off + 30 + ${#member} + LOCAL_SLACK + csize - 1))
  (( slab_end > ZIP_SIZE - 1 )) && slab_end=$((ZIP_SIZE - 1))
  range_get "$loc_off" "$slab_end" "$work/slab.bin"
  python3 -I "$RECIPE_DIR/scripts/spring_zip.py" extract "$work/slab.bin" "$member" "$csize" "$usize" "$crc" "$work/member.flo5"
  python3 -I "$RECIPE_DIR/scripts/member.py" write "$work/member.flo5" "$work/member.json" "$RECIPE_DIR/sources.tsv" "$scene" \
    "$ZIP_SIZE" "$CD_SHA256"
  mv "$work/member.json" "$side"
  mv "$work/member.flo5" "$out"
  wire_bytes=$((wire_bytes + slab_end - loc_off + 1))
  rm -rf "$work"
  fetched=$((fetched + 1))
  kept_bytes=$((kept_bytes + usize))
  echo "[$(date -Is)] $count/$EXPECTED_SCENES scene=$scene frame=$frame compressed=$csize inflated=$usize crc=$crc"
done 3< "$RECIPE_DIR/sources.tsv"

[[ "$count" == "$EXPECTED_SCENES" ]] || { echo "FATAL: scene count $count != $EXPECTED_SCENES" >&2; exit 1; }
n_members="$(find "$MEMBER_DIR" -maxdepth 1 -name '*.flo5' | wc -l)"
[[ "$n_members" == "$EXPECTED_SCENES" ]] || { echo "FATAL: $n_members member files, expected $EXPECTED_SCENES (stray files?)" >&2; exit 1; }
rm -rf "$SCRATCH"
echo "[$(date -Is)] download done dataset=$DATASET_ID scenes=$count fetched=$fetched reused=$reused member_bytes=$kept_bytes range_bytes_this_run=$wire_bytes"
