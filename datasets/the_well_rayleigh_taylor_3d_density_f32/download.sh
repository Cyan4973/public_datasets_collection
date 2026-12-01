#!/usr/bin/env bash
# Range-fetch pinned 128^3 density cubes from The Well rayleigh_taylor_instability
# At_25 train HDF5 file on Hugging Face. The 35.95 GB file is never downloaded
# whole: two small metadata ranges, then 45 exact 8,388,608-byte
# /t0_fields/density[traj, t] cubes (9 trajectories x 5 saved steps) at offsets
# re-derived from the file's own HDF5 layout message. Every range is an exact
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
DATASET_ID="the_well_rayleigh_taylor_3d_density_f32"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
REPO="polymathic-ai/rayleigh_taylor_instability"
REVISION="75166ae3304f95747519ce35c2e03c0c295a2691"
FILE_SIZE=35953573888
HEAD_START=0
HEAD_END=65535
DIMS_START=8392704
DIMS_END=8395103
CUBE_BYTES=8388608
EXPECTED_CUBES=45
UA="openzl-public-datasets-the-well-rayleigh-taylor/1.0"
export PYTHONDONTWRITEBYTECODE=1

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID revision=$REVISION"

rt() { python3 -I "$RECIPE_DIR/scripts/rt_density.py" "$@"; }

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
    echo "cache_hit bytes=$want file=${dest#"$DOWNLOAD_DIR"/}"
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
      && rt check-headers --headers "$hdr" --start "$from" --end "$end" \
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
  echo "fetched bytes=$want range=$start-$end file=${dest#"$DOWNLOAD_DIR"/}"
}

# 1. Live identity and license of the pinned revision.
META_DIR="$DOWNLOAD_DIR/meta"
mkdir -p "$META_DIR"
fetch_small "https://huggingface.co/api/datasets/$REPO/revision/$REVISION" "$META_DIR/revision.json" 2000000
fetch_small "https://huggingface.co/api/datasets/$REPO/tree/$REVISION/data?recursive=true" "$META_DIR/tree_data.json" 2000000
fetch_small "https://huggingface.co/datasets/$REPO/resolve/$REVISION/README.md" "$META_DIR/README.md" 2000000
rt check-meta --revision-json "$META_DIR/revision.json" --tree-json "$META_DIR/tree_data.json" \
  --readme "$META_DIR/README.md" --sources "$RECIPE_DIR/sources.tsv"

# 2. Metadata ranges, layout validation, then the selected density cubes.
PLAN="$DOWNLOAD_DIR/download_plan.tsv"
printf 'file\ttrajectory\ttime_index\tsource_byte_offset\tbytes\tsha256\tlocal_path\n' > "$PLAN.part"
cubes=0
fetched_bytes=0
while IFS=$'\t' read -r file split repo_path size_bytes lfs_sha256 xet_hash <&3; do
  [[ "$file" != "file" ]] || continue
  [[ "$size_bytes" = "$FILE_SIZE" ]] || { echo "FATAL: unexpected size for $repo_path" >&2; exit 1; }
  url="https://huggingface.co/datasets/$REPO/resolve/$REVISION/$repo_path"
  fdir="$DOWNLOAD_DIR/$file"
  mkdir -p "$fdir"
  echo "[$(date -Is)] file=$file split=$split path=$repo_path"
  fetch_range "$url" "$HEAD_START" "$HEAD_END" "$fdir/head.bin" "$lfs_sha256" "$xet_hash"
  fetch_range "$url" "$DIMS_START" "$DIMS_END" "$fdir/dims.bin" "$lfs_sha256" "$xet_hash"
  rt inspect-head --head "$fdir/head.bin" --dims "$fdir/dims.bin" --out "$fdir/layout.json"
  rt plan --layout "$fdir/layout.json" > "$fdir/plan.tsv"
  while IFS=$'\t' read -r traj step offset nbytes name <&4; do
    [[ "$nbytes" = "$CUBE_BYTES" ]] || { echo "FATAL: plan cube size $nbytes != $CUBE_BYTES" >&2; exit 1; }
    dest="$fdir/$name"
    fetch_range "$url" "$offset" $((offset + nbytes - 1)) "$dest" "$lfs_sha256" "$xet_hash"
    if [[ "$(stat -c %s "$dest")" != "$CUBE_BYTES" ]] || ! rt check-cube --file "$dest"; then
      mv "$dest" "$dest.invalid"
      echo "FATAL: semantically invalid density cube trajectory=$traj time_index=$step" >&2
      exit 1
    fi
    printf '%s\t%s\t%s\t%s\t%s\t%s\t%s\n' "$file" "$traj" "$step" "$offset" "$nbytes" \
      "$(sha256sum "$dest" | awk '{print $1}')" "${dest#"$DATA_ROOT"/}" >> "$PLAN.part"
    cubes=$((cubes + 1))
    fetched_bytes=$((fetched_bytes + nbytes))
    echo "[$(date -Is)] cubes=$cubes trajectory=$traj time_index=$step"
  done 4< "$fdir/plan.tsv"
done 3< "$RECIPE_DIR/sources.tsv"
mv "$PLAN.part" "$PLAN"

if [[ "$cubes" != "$EXPECTED_CUBES" ]]; then
  echo "FATAL: fetched $cubes cubes, expected $EXPECTED_CUBES" >&2
  exit 1
fi
echo "[$(date -Is)] download done dataset=$DATASET_ID cubes=$cubes cube_bytes=$fetched_bytes"
