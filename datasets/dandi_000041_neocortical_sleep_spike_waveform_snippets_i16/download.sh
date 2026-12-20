#!/usr/bin/env bash
# Range-fetch the HDF5 chunks of 1-3 SpikeWaveforms<k>/data arrays (shanks)
# from each of the 9 pinned session NWB files (15 arrays in selection.tsv) of
# the published DANDI:000041 version 0.261104.0300, plus the HDF5 metadata needed to locate and validate
# them. Whole files (1.5-8.7 GB each) are never fetched; nothing else
# (LFP, spike times, unselected shanks) is fetched either.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="dandi_000041_neocortical_sleep_spike_waveform_snippets_i16"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
API="https://api.dandiarchive.org/api/dandisets/000041/versions/0.261104.0300"
MAX_META_ROUNDS=40

mkdir -p "$DOWNLOAD_DIR/metadata" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

# shellcheck source=scripts/range_lib.sh
source "$RECIPE_DIR/scripts/range_lib.sh"
export PYTHONDONTWRITEBYTECODE=1
TOOL=(python3 "$RECIPE_DIR/scripts/spk.py")
ARGS=(--download-dir "$DOWNLOAD_DIR" --recipe-dir "$RECIPE_DIR")

python3 "$RECIPE_DIR/scripts/selftest.py"

# 1. Live license, access, the 22-asset listing and the 9 selected asset records.
fetch_small "$API/" "$DOWNLOAD_DIR/metadata/dandiset_version.json" 2000000
fetch_small "$API/assets/?page_size=1000&order=path" "$DOWNLOAD_DIR/metadata/assets_listing.json" 5000000
for asset_id in $(tail -n +2 "$RECIPE_DIR/selection.tsv" | cut -f2 | sort -u); do
  fetch_small "$API/assets/$asset_id/" "$DOWNLOAD_DIR/metadata/asset_$asset_id.json" 1000000
done
"${TOOL[@]}" check-metadata "${ARGS[@]}"

# 2. HDF5 metadata walk: superblock -> root -> processing -> ecephys ->
#    SpikeWaveforms<k> -> data (+ its chunk B-tree), over 64 KiB blocks of the
#    public S3 blob, fetching each block the parser reports missing until all 15
#    arrays of the 9 files resolve (the 2026-12-20 probes needed 7-16 blocks per
#    file, 96 in total, 6.3 MB; shanks of one file share the block cache). meta-plan stops on any change of shape, dtype, filter,
#    conversion, description or chunk address instead of guessing.
complete=0
for round in $(seq 1 "$MAX_META_ROUNDS"); do
  set +e
  "${TOOL[@]}" meta-plan "${ARGS[@]}"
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
      "$DOWNLOAD_DIR/sessions/$asset_id/meta/blk_$(printf '%06d' "$block").bin" "$total" "$etag"
  done < "$DOWNLOAD_DIR/block_requests.tsv"
done
[ "$complete" = 1 ] || die "HDF5 metadata did not resolve within $MAX_META_ROUNDS rounds"

# 3. The deflate-compressed chunks themselves: 21 exact byte ranges,
#    450,886,856 bytes (addresses and sizes enforced against selection.tsv by
#    meta-plan; every 206 must carry the pinned Content-Range total and ETag).
while IFS=$'\t' read -r asset_id _chunk start end url total etag local_path; do
  [ "$asset_id" != "asset_id" ] || continue
  fetch_range "$url" "$start" "$end" "$DOWNLOAD_DIR/$local_path" "$total" "$etag"
done < "$DOWNLOAD_DIR/data_ranges.tsv"

# 4. Semantic validation: exact deflate framing and inflated size, zero edge-chunk
#    padding, the session's lattice, non-degenerate codes and a snippet-aligned
#    trough; records the SHA-256 of every compressed chunk in range_sha256.tsv.
"${TOOL[@]}" inventory "${ARGS[@]}"

echo "[$(date -Is)] download done dataset=$DATASET_ID bytes=$(du -sb "$DOWNLOAD_DIR" | cut -f1)"
