#!/usr/bin/env bash
# Range-fetch, from the 20 pinned imaging-plane NWB files of the published
# DANDI:001337 version 0.250814.1917, the HDF5 metadata blocks needed to locate
# /acquisition/<series>/data (the raw TwoPhotonSeries photon counts) plus only
# the 256 deflate chunks of its first time-chunk row (frames 0-160), which lie
# in one contiguous byte span per file. Never fetches whole 92-163 MB NWB
# files or any other dataset. About 88 MB in total.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="dandi_001337_zebrafish_hindbrain_2p_photon_counts_u8"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
API="https://api.dandiarchive.org/api/dandisets/001337/versions/0.250814.1917"
MAX_META_ROUNDS=40
EXPECTED_CHUNKS="$(tail -n +2 "$RECIPE_DIR/chunks.tsv" | wc -l)"
EXPECTED_CHUNK_BYTES="$(awk -F'\t' 'NR>1{s+=$6} END{print s}' "$RECIPE_DIR/chunks.tsv")"

mkdir -p "$DOWNLOAD_DIR/metadata" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

# shellcheck source=scripts/range_lib.sh
source "$RECIPE_DIR/scripts/range_lib.sh"
export PYTHONDONTWRITEBYTECODE=1
TOOL=(python3 -I "$RECIPE_DIR/scripts/zf2p.py")

python3 -I "$RECIPE_DIR/scripts/selftest.py"

# 1. Live license, access status, file count and per-asset identity of the
#    pinned files (published, immutable version).
fetch_small "$API/" "$DOWNLOAD_DIR/metadata/dandiset_version.json" 5000000
for asset_id in $(tail -n +2 "$RECIPE_DIR/files.tsv" | cut -f4); do
  fetch_small "$API/assets/$asset_id/" "$DOWNLOAD_DIR/metadata/asset_$asset_id.json" 1000000
done
"${TOOL[@]}" check-metadata --download-dir "$DOWNLOAD_DIR" --recipe-dir "$RECIPE_DIR"

# 2. HDF5 metadata: the pinned 64 KiB blocks that the superblock ->
#    /identifier -> /acquisition/<series> -> /general (devices, imaging plane,
#    subject) -> pruned chunk B-tree walk reads. meta-plan reports any block
#    still missing (pinned first, then whatever the walk needs); normally one
#    round.
complete=0
for round in $(seq 1 "$MAX_META_ROUNDS"); do
  set +e
  "${TOOL[@]}" meta-plan --download-dir "$DOWNLOAD_DIR" --recipe-dir "$RECIPE_DIR"
  status=$?
  set -e
  if [ "$status" = 0 ]; then
    complete=1
    break
  fi
  [ "$status" = 3 ] || exit "$status"
  echo "metadata round=$round"
  while IFS=$'\t' read -r asset_id block start end url total etag; do
    [ "$asset_id" != "asset_id" ] || continue
    fetch_range "$url" "$start" "$end" \
      "$DOWNLOAD_DIR/files/$asset_id/meta/blk_$(printf '%06d' "$block").bin" "$total" "$etag"
  done < "$DOWNLOAD_DIR/block_requests.tsv"
done
[ "$complete" = 1 ] || die "HDF5 metadata did not resolve within $MAX_META_ROUNDS rounds"

# 3. Exact byte spans holding the time-row-0 chunks (meta-plan already
#    re-derived every chunk address/size from the B-tree and matched chunks.tsv).
n=0
while IFS=$'\t' read -r asset_id start end _length url total etag local_path; do
  [ "$asset_id" != "asset_id" ] || continue
  fetch_range "$url" "$start" "$end" "$DOWNLOAD_DIR/$local_path" "$total" "$etag"
  n=$((n + 1))
done < "$DOWNLOAD_DIR/span_ranges.tsv"
echo "span ranges fetched=$n"

# 4. Semantic validation: every chunk inflates to exactly one full
#    [161, 32, 32] uint8 chunk (164,864 bytes), no file is all zero;
#    SHA-256 per chunk in inventory.tsv.
"${TOOL[@]}" inventory --download-dir "$DOWNLOAD_DIR" --recipe-dir "$RECIPE_DIR"
chunks="$(tail -n +2 "$DOWNLOAD_DIR/inventory.tsv" | wc -l)"
chunk_bytes="$(awk -F'\t' 'NR>1{s+=$5} END{print s}' "$DOWNLOAD_DIR/inventory.tsv")"
[ "$chunks" = "$EXPECTED_CHUNKS" ] || die "inventory has $chunks chunks, expected $EXPECTED_CHUNKS"
[ "$chunk_bytes" = "$EXPECTED_CHUNK_BYTES" ] || die "chunk bytes $chunk_bytes != $EXPECTED_CHUNK_BYTES"

echo "[$(date -Is)] download done dataset=$DATASET_ID bytes=$(du -sb "$DOWNLOAD_DIR" | cut -f1)"
