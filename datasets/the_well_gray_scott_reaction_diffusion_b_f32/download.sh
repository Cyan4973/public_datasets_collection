#!/usr/bin/env bash
# Range-fetch pinned Gray-Scott B-concentration snapshots from The Well
# gray_scott_reaction_diffusion HDF5 files on Hugging Face. The six 21 GB train
# files are never downloaded whole: per file, two small metadata ranges, then
# the selected 65,536-byte (128 x 128 float32) snapshots of /t0_fields/B at
# offsets re-derived from each file's own HDF5 layout message. Every range is
# an exact HTTP 206 response carrying the file's pinned LFS sha256 / xet hash,
# resumable at byte granularity.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in
  /*) DATA_ROOT="$DATA_DIR" ;;
  *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;;
esac
DATASET_ID="the_well_gray_scott_reaction_diffusion_b_f32"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
REPO="polymathic-ai/gray_scott_reaction_diffusion"
REVISION="913ef5679d5c4b4ccd6fcd52c055509dfbf190f9"
FILE_SIZE=21021851648
HEAD_START=0
HEAD_END=65535
DIMS_START=8392704
DIMS_END=8397995
SNAPSHOT_BYTES=65536
EXPECTED_SNAPSHOTS=1800
UA="openzl-public-datasets-the-well-gray-scott-b/1.0"
export PYTHONDONTWRITEBYTECODE=1

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID revision=$REVISION"

gs() { python3 -I "$RECIPE_DIR/scripts/gs_b.py" "$@"; }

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
      && gs check-headers --headers "$hdr" --start "$from" --end "$end" \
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

# 1. Live identity and license of the pinned revision; the pinned dataset card
#    also supplies the list of stationary training trajectories.
META_DIR="$DOWNLOAD_DIR/meta"
mkdir -p "$META_DIR"
fetch_small "https://huggingface.co/api/datasets/$REPO/revision/$REVISION" "$META_DIR/revision.json" 2000000
fetch_small "https://huggingface.co/api/datasets/$REPO/tree/$REVISION/data?recursive=true" "$META_DIR/tree_data.json" 2000000
fetch_small "https://huggingface.co/datasets/$REPO/resolve/$REVISION/README.md" "$META_DIR/README.md" 2000000
gs check-meta --revision-json "$META_DIR/revision.json" --tree-json "$META_DIR/tree_data.json" \
  --readme "$META_DIR/README.md" --sources "$RECIPE_DIR/sources.tsv"

# 2. Per file: metadata ranges, layout validation, then the selected snapshots.
PLAN="$DOWNLOAD_DIR/download_plan.tsv"
printf 'regime\ttrajectory\ttime_index\tsource_byte_offset\tbytes\tsha256\tlocal_path\n' > "$PLAN.part"
snapshots=0
snapshot_bytes=0
while IFS=$'\t' read -r regime F k repo_path size_bytes lfs_sha256 xet_hash <&3; do
  [[ "$regime" != "regime" ]] || continue
  [[ "$size_bytes" = "$FILE_SIZE" ]] || { echo "FATAL: unexpected size for $repo_path" >&2; exit 1; }
  url="https://huggingface.co/datasets/$REPO/resolve/$REVISION/$repo_path"
  rdir="$DOWNLOAD_DIR/$regime"
  mkdir -p "$rdir"
  echo "[$(date -Is)] regime=$regime F=$F k=$k file=$repo_path"
  fetch_range "$url" "$HEAD_START" "$HEAD_END" "$rdir/head.bin" "$lfs_sha256" "$xet_hash"
  fetch_range "$url" "$DIMS_START" "$DIMS_END" "$rdir/dims.bin" "$lfs_sha256" "$xet_hash"
  gs inspect-head --sources "$RECIPE_DIR/sources.tsv" --regime "$regime" \
    --head "$rdir/head.bin" --dims "$rdir/dims.bin" --out "$rdir/layout.json"
  gs plan --sources "$RECIPE_DIR/sources.tsv" --readme "$META_DIR/README.md" \
    --regime "$regime" --layout "$rdir/layout.json" > "$rdir/plan.tsv"
  regime_count=0
  while IFS=$'\t' read -r traj step offset name <&4; do
    dest="$rdir/$name"
    fetch_range "$url" "$offset" $((offset + SNAPSHOT_BYTES - 1)) "$dest" "$lfs_sha256" "$xet_hash"
    if ! gs check-snapshot --file "$dest"; then
      mv "$dest" "$dest.invalid"
      echo "FATAL: semantically invalid B snapshot regime=$regime trajectory=$traj step=$step" >&2
      exit 1
    fi
    printf '%s\t%s\t%s\t%s\t%s\t%s\t%s\n' "$regime" "$traj" "$step" "$offset" "$SNAPSHOT_BYTES" \
      "$(sha256sum "$dest" | awk '{print $1}')" "${dest#"$DATA_ROOT"/}" >> "$PLAN.part"
    snapshots=$((snapshots + 1))
    snapshot_bytes=$((snapshot_bytes + SNAPSHOT_BYTES))
    regime_count=$((regime_count + 1))
    (( regime_count % 40 )) || echo "[$(date -Is)] regime=$regime fetched=$regime_count total=$snapshots"
  done 4< "$rdir/plan.tsv"
  echo "[$(date -Is)] regime=$regime snapshots=$regime_count"
done 3< "$RECIPE_DIR/sources.tsv"
mv "$PLAN.part" "$PLAN"

if [[ "$snapshots" != "$EXPECTED_SNAPSHOTS" ]]; then
  echo "FATAL: fetched $snapshots snapshots, expected $EXPECTED_SNAPSHOTS" >&2
  exit 1
fi
echo "[$(date -Is)] download done dataset=$DATASET_ID snapshots=$snapshots snapshot_bytes=$snapshot_bytes"
