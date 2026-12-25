#!/usr/bin/env bash
# Range-fetch the leading 25 s (750,000 values at 30 kHz) of
# /processing/behavior/BehavioralTimeSeries/accelerometer/data -- as whole
# deflate chunks -- plus the HDF5 metadata needed to locate them, from all 77
# pinned session NWB files of the DANDI:001211 draft. The 10-51 GB files
# (imaging) are never fetched whole; pupil, whisking and imaging data are never
# fetched.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="dandi_001211_mouse_body_accelerometer_voltage_lattice_f64"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
MAX_META_ROUNDS=80
JOBS="${JOBS:-8}"

mkdir -p "$DOWNLOAD_DIR/metadata" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

# shellcheck source=scripts/range_lib.sh
source "$RECIPE_DIR/scripts/range_lib.sh"
export PYTHONDONTWRITEBYTECODE=1
TOOL=(python3 "$RECIPE_DIR/scripts/accel.py")

python3 "$RECIPE_DIR/scripts/selftest.py"

# 1. Live license, access status and the full asset listing (one page, with
#    per-asset metadata: identity, digests, contentUrl, subject, species,
#    session) of the draft version. The dandiset has no published version, so
#    every pinned asset must still be listed unchanged (asset id, path, size,
#    blob, dandi-etag, sha2-256); unpinned new uploads are reported and ignored.
API="https://api.dandiarchive.org/api/dandisets/001211/versions/draft"
fetch_small "$API/" "$DOWNLOAD_DIR/metadata/dandiset_version.json" 2000000
fetch_small "$API/assets/?page_size=1000&order=path&metadata=true" \
  "$DOWNLOAD_DIR/metadata/assets_listing.json" 20000000
"${TOOL[@]}" check-metadata --download-dir "$DOWNLOAD_DIR" --recipe-dir "$RECIPE_DIR"

# 2. HDF5 metadata: superblock -> root -> processing -> behavior ->
#    BehavioralTimeSeries -> accelerometer -> data / starting_time headers and
#    the full chunk B-tree, over 4 KiB blocks of the pinned S3 blobs, fetching
#    each block the parser reports missing until every session resolves (the
#    2026-12-25 probe walk needed 19-39 blocks per file, ~7.4 MB in total).
#    meta-plan stops on any re-shaped, re-typed, re-filtered or re-described
#    dataset, or any moved chunk, instead of guessing.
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
  echo "metadata round=$round blocks=$(wc -l < "$DOWNLOAD_DIR/block_list.txt")"
  fetch_range_list "$DOWNLOAD_DIR/block_list.txt" "$JOBS" > "$LOG_DIR/meta_round_$round.log"
done
[ "$complete" = 1 ] || die "HDF5 metadata did not resolve within $MAX_META_ROUNDS rounds"

# 3. Leading runs: one contiguous byte range per session holding its leading
#    ceil(750000 / C) deflate chunks; 77 ranges, 81,495,968 bytes in the pinned
#    plan. Every 206 must carry Content-Range START-END/<pinned file size> and
#    the pinned ETag (= DANDI etag); complete files are kept on re-runs.
fetch_range_list "$DOWNLOAD_DIR/data_list.txt" "$JOBS"

# 4. Semantic validation: inflate every leading chunk, require an all-zero
#    padding column for (C, 2) chunks, apply the value policy (finite, |v| <=
#    10.5 V, zero share < 50%, one affine lattice with step 0.000322 V +-0.5%)
#    and the flatline / duplicate rules; record the SHA-256 of every run,
#    compressed chunk and decoded leading run (range_sha256.tsv).
"${TOOL[@]}" inventory --download-dir "$DOWNLOAD_DIR" --recipe-dir "$RECIPE_DIR"

echo "[$(date -Is)] download done dataset=$DATASET_ID bytes=$(du -sb "$DOWNLOAD_DIR" | cut -f1)"
