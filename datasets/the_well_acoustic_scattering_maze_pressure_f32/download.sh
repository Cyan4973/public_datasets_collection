#!/usr/bin/env bash
# Range-fetch pinned acoustic pressure frames from The Well acoustic_scattering_maze
# HDF5 chunk files on Hugging Face. The five 16 GB train chunks are never
# downloaded whole: per chunk, two small metadata ranges, then for 25
# trajectories one 262,144-byte density map (QA only, never emitted) and five
# 262,144-byte (256 x 256 float32) /t0_fields/pressure frames, at offsets
# re-derived from each file's own HDF5 layout messages. Every range is an exact
# HTTP 206 response carrying the file's pinned LFS sha256 / xet hash, resumable
# at byte granularity.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in
  /*) DATA_ROOT="$DATA_DIR" ;;
  *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;;
esac
DATASET_ID="the_well_acoustic_scattering_maze_pressure_f32"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
REPO="polymathic-ai/acoustic_scattering_maze"
REVISION="8df383a3223f40f7ce66fe77b4ff4d7006dbc272"
FILE_SIZE=15980298240
HEAD_START=0
HEAD_END=65535
DIMS_START=8392704
DIMS_END=8396583
EXPECTED_FRAMES=625
EXPECTED_DENSITY=125
UA="openzl-public-datasets-the-well-acoustic-maze/1.0"
export PYTHONDONTWRITEBYTECODE=1

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID revision=$REVISION"

asm() { python3 -I "$RECIPE_DIR/scripts/asm_p.py" "$@"; }

fetch_small() {
  local url="$1" dest="$2" max_bytes="$3"
  rm -f "$dest.part"
  curl --fail --silent --show-error --location --globoff \
    --retry 5 --retry-delay 3 --retry-all-errors --max-time 180 \
    --max-filesize "$max_bytes" --user-agent "$UA" \
    --output "$dest.part" "$url"
  mv "$dest.part" "$dest"
}

# fetch_range URL START END DEST LFS_SHA256 XET_HASH
# Appends only bytes from validated 206 responses whose Content-Range starts
# exactly at the resume offset, so an interrupted run resumes where it stopped.
fetch_range() {
  local url="$1" start="$2" end="$3" dest="$4" lfs="$5" xet="$6"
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
      && asm check-headers --headers "$hdr" --start "$from" --end "$end" \
           --total "$FILE_SIZE" --identity "$lfs" --identity "$xet"; then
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
asm check-meta --revision-json "$META_DIR/revision.json" --tree-json "$META_DIR/tree_data.json" \
  --readme "$META_DIR/README.md" --sources "$RECIPE_DIR/sources.tsv"

# 2. Per chunk: metadata ranges, layout validation, then density maps and frames.
PLAN="$DOWNLOAD_DIR/download_plan.tsv"
printf 'chunk\tkind\ttrajectory\ttime_index\tsource_byte_offset\tbytes\tsha256\tlocal_path\n' > "$PLAN.part"
frames=0
densities=0
fetched_bytes=0
while IFS=$'\t' read -r chunk split repo_path size_bytes lfs_sha256 xet_hash <&3; do
  [[ "$chunk" != "chunk" ]] || continue
  [[ "$size_bytes" = "$FILE_SIZE" ]] || { echo "FATAL: unexpected size for $repo_path" >&2; exit 1; }
  url="https://huggingface.co/datasets/$REPO/resolve/$REVISION/$repo_path"
  cdir="$DOWNLOAD_DIR/$(printf 'chunk_%02d' "$chunk")"
  mkdir -p "$cdir"
  echo "[$(date -Is)] chunk=$chunk split=$split file=$repo_path"
  fetch_range "$url" "$HEAD_START" "$HEAD_END" "$cdir/head.bin" "$lfs_sha256" "$xet_hash"
  fetch_range "$url" "$DIMS_START" "$DIMS_END" "$cdir/dims.bin" "$lfs_sha256" "$xet_hash"
  asm inspect-head --head "$cdir/head.bin" --dims "$cdir/dims.bin" --out "$cdir/layout.json"
  asm plan --layout "$cdir/layout.json" > "$cdir/plan.tsv"
  chunk_count=0
  while IFS=$'\t' read -r kind traj step offset nbytes name <&4; do
    dest="$cdir/$name"
    fetch_range "$url" "$offset" $((offset + nbytes - 1)) "$dest" "$lfs_sha256" "$xet_hash"
    if [[ "$kind" = "density" ]]; then
      check="check-density"
    else
      check="check-frame"
    fi
    if ! asm "$check" --file "$dest"; then
      mv "$dest" "$dest.invalid"
      echo "FATAL: semantically invalid $kind slab chunk=$chunk trajectory=$traj step=$step" >&2
      exit 1
    fi
    printf '%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\n' "$chunk" "$kind" "$traj" "$step" "$offset" "$nbytes" \
      "$(sha256sum "$dest" | awk '{print $1}')" "${dest#"$DATA_ROOT"/}" >> "$PLAN.part"
    if [[ "$kind" = "density" ]]; then
      densities=$((densities + 1))
    else
      frames=$((frames + 1))
    fi
    fetched_bytes=$((fetched_bytes + nbytes))
    chunk_count=$((chunk_count + 1))
    (( chunk_count % 30 )) || echo "[$(date -Is)] chunk=$chunk fetched=$chunk_count frames_total=$frames"
  done 4< "$cdir/plan.tsv"
  echo "[$(date -Is)] chunk=$chunk slabs=$chunk_count"
done 3< "$RECIPE_DIR/sources.tsv"
mv "$PLAN.part" "$PLAN"

if [[ "$frames" != "$EXPECTED_FRAMES" || "$densities" != "$EXPECTED_DENSITY" ]]; then
  echo "FATAL: fetched $frames frames / $densities density maps, expected $EXPECTED_FRAMES / $EXPECTED_DENSITY" >&2
  exit 1
fi
echo "[$(date -Is)] download done dataset=$DATASET_ID frames=$frames density_maps=$densities slab_bytes=$fetched_bytes"
