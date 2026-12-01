#!/usr/bin/env bash
# Range-fetch pinned particle-concentration frames from The Well active_matter
# HDF5 files on Hugging Face. The 45 train files (276 MB - 1.2 GB each,
# 39.6 GB in total) are never downloaded whole: per file, two small metadata
# ranges, then for every trajectory six 262,144-byte (256 x 256 float32)
# /t0_fields/concentration frames at offsets re-derived from the file's own
# HDF5 layout message (the trajectory count differs from file to file). Every
# range is an exact HTTP 206 response carrying the file's pinned LFS sha256 /
# xet hash, resumable at byte granularity.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in
  /*) DATA_ROOT="$DATA_DIR" ;;
  *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;;
esac
DATASET_ID="the_well_active_matter_concentration_f32"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
REPO="polymathic-ai/active_matter"
REVISION="dc3e9135a75b4e5a0d979086219fc97fe668f7a3"
HEAD_START=0
HEAD_END=65535
DIMS_START=8392704
DIMS_END=8395599
FRAME_BYTES=262144
EXPECTED_FRAMES=1050
UA="openzl-public-datasets-the-well-active-matter/1.0"
export PYTHONDONTWRITEBYTECODE=1

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID revision=$REVISION"

amc() { python3 -I "$RECIPE_DIR/scripts/am_c.py" "$@"; }

fetch_small() {
  local url="$1" dest="$2" max_bytes="$3"
  rm -f "$dest.part"
  curl --fail --silent --show-error --location --globoff \
    --retry 5 --retry-delay 3 --retry-all-errors --max-time 180 \
    --max-filesize "$max_bytes" --user-agent "$UA" \
    --output "$dest.part" "$url"
  mv "$dest.part" "$dest"
}

# fetch_range URL START END DEST FILE_SIZE LFS_SHA256 XET_HASH
# Appends only bytes from validated 206 responses whose Content-Range starts
# exactly at the resume offset, so an interrupted run resumes where it stopped.
fetch_range() {
  local url="$1" start="$2" end="$3" dest="$4" total="$5" lfs="$6" xet="$7"
  local want=$((end - start + 1))
  local part="$dest.part" chunk="$dest.chunk" hdr="$dest.headers"
  local attempt have from rc got
  if [[ -f "$dest" ]] && [[ "$(stat -c %s "$dest")" = "$want" ]]; then
    return 0
  fi
  rm -f "$dest"
  for attempt in 1 2 3 4 5 6 7 8; do
    have=0
    [[ -f "$part" ]] && have="$(stat -c %s "$part")"
    if (( have > want )); then
      rm -f "$part"
      have=0
    fi
    (( have == want )) && break
    from=$((start + have))
    rm -f "$chunk" "$hdr"
    rc=0
    curl --fail --silent --show-error --location --globoff \
      --retry 5 --retry-delay 5 --retry-all-errors \
      --connect-timeout 60 --speed-limit 1024 --speed-time 120 \
      --max-filesize $((want - have + 4096)) \
      --range "$from-$end" --user-agent "$UA" \
      --dump-header "$hdr" --output "$chunk" "$url" || rc=$?
    got=0
    [[ -f "$chunk" ]] && got="$(stat -c %s "$chunk")"
    if (( got > 0 && got <= want - have )) \
      && amc check-headers --headers "$hdr" --start "$from" --end "$end" \
           --total "$total" --identity "$lfs" --identity "$xet"; then
      cat "$chunk" >> "$part"
    else
      echo "attempt=$attempt rc=$rc discarded response bytes=$got range=$from-$end" >&2
    fi
    rm -f "$chunk"
    (( rc == 0 )) || sleep $((attempt * 10))
  done
  have=0
  [[ -f "$part" ]] && have="$(stat -c %s "$part")"
  if [[ "$have" != "$want" ]]; then
    echo "FATAL: range $start-$end incomplete after retries (have $have of $want bytes)" >&2
    exit 1
  fi
  rm -f "$hdr"
  mv "$part" "$dest"
}

# 1. Live identity and license of the pinned revision.
META_DIR="$DOWNLOAD_DIR/meta"
mkdir -p "$META_DIR"
fetch_small "https://huggingface.co/api/datasets/$REPO/revision/$REVISION" "$META_DIR/revision.json" 2000000
fetch_small "https://huggingface.co/api/datasets/$REPO/tree/$REVISION/data?recursive=true" "$META_DIR/tree_data.json" 2000000
fetch_small "https://huggingface.co/datasets/$REPO/resolve/$REVISION/README.md" "$META_DIR/README.md" 2000000
amc check-meta --revision-json "$META_DIR/revision.json" --tree-json "$META_DIR/tree_data.json" \
  --readme "$META_DIR/README.md" --sources "$RECIPE_DIR/sources.tsv"

# 2. Per file: metadata ranges, layout validation, then the planned frames.
PLAN="$DOWNLOAD_DIR/download_plan.tsv"
printf 'file_index\ttrajectory\ttime_index\tsource_byte_offset\tbytes\tsha256\tlocal_path\n' > "$PLAN.part"
frames=0
fetched_bytes=0
while IFS=$'\t' read -r idx zeta alpha ntraj repo_path size_bytes lfs_sha256 xet_hash <&3; do
  [[ "$idx" != "file_index" ]] || continue
  url="https://huggingface.co/datasets/$REPO/resolve/$REVISION/$repo_path"
  fdir="$DOWNLOAD_DIR/$(printf 'file_%02d' "$idx")"
  mkdir -p "$fdir"
  echo "[$(date -Is)] file=$idx zeta=$zeta alpha=$alpha n_trajectories=$ntraj path=$repo_path"
  fetch_range "$url" "$HEAD_START" "$HEAD_END" "$fdir/head.bin" "$size_bytes" "$lfs_sha256" "$xet_hash"
  fetch_range "$url" "$DIMS_START" "$DIMS_END" "$fdir/dims.bin" "$size_bytes" "$lfs_sha256" "$xet_hash"
  amc inspect-head --sources "$RECIPE_DIR/sources.tsv" --file-index "$idx" \
    --head "$fdir/head.bin" --dims "$fdir/dims.bin" --out "$fdir/layout.json"
  amc plan --layout "$fdir/layout.json" --file-index "$idx" > "$fdir/plan.tsv"
  file_count=0
  while IFS=$'\t' read -r traj step offset nbytes name <&4; do
    [[ "$nbytes" = "$FRAME_BYTES" ]] || { echo "FATAL: unexpected slab size $nbytes" >&2; exit 1; }
    dest="$fdir/$name"
    fetch_range "$url" "$offset" $((offset + nbytes - 1)) "$dest" "$size_bytes" "$lfs_sha256" "$xet_hash"
    if [[ "$(stat -c %s "$dest")" != "$FRAME_BYTES" ]] || ! amc check-frame --file "$dest"; then
      mv "$dest" "$dest.invalid"
      echo "FATAL: semantically invalid concentration frame file=$idx trajectory=$traj step=$step" >&2
      exit 1
    fi
    printf '%s\t%s\t%s\t%s\t%s\t%s\t%s\n' "$idx" "$traj" "$step" "$offset" "$nbytes" \
      "$(sha256sum "$dest" | awk '{print $1}')" "${dest#"$DATA_ROOT"/}" >> "$PLAN.part"
    frames=$((frames + 1))
    fetched_bytes=$((fetched_bytes + nbytes))
    file_count=$((file_count + 1))
  done 4< "$fdir/plan.tsv"
  echo "[$(date -Is)] file=$idx frames=$file_count frames_total=$frames"
done 3< "$RECIPE_DIR/sources.tsv"
mv "$PLAN.part" "$PLAN"

if [[ "$frames" != "$EXPECTED_FRAMES" ]]; then
  echo "FATAL: fetched $frames frames, expected $EXPECTED_FRAMES" >&2
  exit 1
fi
echo "[$(date -Is)] download done dataset=$DATASET_ID frames=$frames slab_bytes=$fetched_bytes"
