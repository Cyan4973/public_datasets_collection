#!/usr/bin/env bash
# Range-fetch /acquisition/behavior/theta_at_base/{data,timestamps} (plus the
# HDF5 metadata needed to locate them) from all 52 session NWB files of the
# published DANDI:000013 version 0.220126.2143. Never fetches whole files
# (11.4 GB); no other behavior series, CurrentClampSeries or SpikeTrain is
# ever fetched.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="dandi_000013_whisker_base_angle_f64"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
API="https://api.dandiarchive.org/api/dandisets/000013/versions/0.220126.2143"
MAX_META_ROUNDS=40

mkdir -p "$DOWNLOAD_DIR/metadata" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

# shellcheck source=scripts/range_lib.sh
source "$RECIPE_DIR/scripts/range_lib.sh"
export PYTHONDONTWRITEBYTECODE=1
TOOL=(python3 "$RECIPE_DIR/scripts/whisker.py")

python3 "$RECIPE_DIR/scripts/selftest.py"

# 1. Live license, access status, the full 52-asset listing (all are kept) and
#    the per-asset identity records.
fetch_small "$API/" "$DOWNLOAD_DIR/metadata/dandiset_version.json" 2000000
fetch_small "$API/assets/?page_size=1000&order=path" "$DOWNLOAD_DIR/metadata/assets_listing.json" 5000000
for asset_id in $(tail -n +2 "$RECIPE_DIR/sessions.tsv" | cut -f2); do
  fetch_small "$API/assets/$asset_id/" "$DOWNLOAD_DIR/metadata/asset_$asset_id.json" 1000000
done
"${TOOL[@]}" check-metadata --download-dir "$DOWNLOAD_DIR" --recipe-dir "$RECIPE_DIR"

# 2. HDF5 metadata: superblock -> root -> acquisition -> behavior ->
#    theta_at_base -> data / timestamps headers, over 64 KiB blocks, fetching
#    each block the parser reports missing until every session resolves (the
#    2026-11-30 probe needed 8-9 blocks per file, 424 blocks = 27.8 MB in
#    total). meta-plan stops on any chunked, filtered, reshaped or re-described
#    dataset or any moved address instead of guessing.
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
      "$DOWNLOAD_DIR/sessions/$asset_id/meta/blk_$(printf '%06d' "$block").bin" "$total" "$etag"
  done < "$DOWNLOAD_DIR/block_requests.tsv"
done
[ "$complete" = 1 ] || die "HDF5 metadata did not resolve within $MAX_META_ROUNDS rounds"

# 3. Exact contiguous spans: theta_at_base/data (8 x N bytes) and
#    theta_at_base/timestamps (8 x N bytes) per session; 104 ranges,
#    458,168,736 bytes (meta-plan already enforced every address pin).
while IFS=$'\t' read -r asset_id _kind start end url total etag local_path; do
  [ "$asset_id" != "asset_id" ] || continue
  fetch_range "$url" "$start" "$end" "$DOWNLOAD_DIR/$local_path" "$total" "$etag"
done < "$DOWNLOAD_DIR/data_ranges.tsv"

# 4. Semantic validation: value policy (only canonical NaN dropouts, no Inf,
#    finite angles within +-180 deg, NaN share <= 0.10, >= 1000 distinct
#    values), timestamps strictly increasing with >= 99% 1 ms frame steps;
#    record the SHA-256 of every span.
"${TOOL[@]}" inventory --download-dir "$DOWNLOAD_DIR" --recipe-dir "$RECIPE_DIR"

echo "[$(date -Is)] download done dataset=$DATASET_ID bytes=$(du -sb "$DOWNLOAD_DIR" | cut -f1)"
