#!/usr/bin/env bash
# Range-fetch the 13 pinned 'loose seal recording for movie M' CurrentClampSeries data arrays
# (plus the HDF5 metadata blocks needed to locate and validate them) from 13 cell NWB files of
# DANDI:000168 (draft; Rozsa et al., HHMI Janelia GENIE, CC BY 4.0). Never fetches whole files
# (1.4-17 GB each, mostly two-photon movies); movies, stimulus series, voltage-clamp recordings
# and every other object are never fetched.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="dandi_000168_gcamp8_loose_seal_cell_attached_voltage_f64"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
API="https://api.dandiarchive.org/api/dandisets/000168"
MAX_META_ROUNDS=60
JOBS="${JOBS:-6}"

mkdir -p "$DOWNLOAD_DIR/metadata" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

# shellcheck source=scripts/range_lib.sh
source "$RECIPE_DIR/scripts/range_lib.sh"
export PYTHONDONTWRITEBYTECODE=1
TOOL=(python3 "$RECIPE_DIR/scripts/lsr.py")

python3 "$RECIPE_DIR/scripts/selftest.py"

# 1. Live license / access (version JSON), draft status (dandiset JSON, informational) and the
#    full asset listing with per-asset metadata. Every pinned asset must still have the pinned
#    asset id, path, blob, size, sha2-256, etag and S3 contentUrl (content drift is fatal).
fetch_small "$API/versions/draft/" "$DOWNLOAD_DIR/metadata/version.json" 2000000
fetch_small "$API/" "$DOWNLOAD_DIR/metadata/dandiset.json" 200000
fetch_small "$API/versions/draft/assets/?page_size=200&order=path&metadata=true" \
  "$DOWNLOAD_DIR/metadata/assets.json" 20000000
"${TOOL[@]}" check-metadata --download-dir "$DOWNLOAD_DIR" --recipe-dir "$RECIPE_DIR"

# 2. HDF5 metadata: superblock -> root -> acquisition -> earlier and pinned recording groups ->
#    data / gain / starting_time headers, over 8 KiB blocks, fetching each block the parser
#    reports missing until every file resolves (author-time probe: 6 rounds, 118 blocks,
#    ~0.97 MB). meta-plan stops on any changed type, unit, gain, rate, dtype, layout, filter,
#    length or address instead of guessing.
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

# 3. Exact contiguous data spans (8 x N bytes per recording, 877,776,888 bytes in total) in
#    20,000,000-byte transfer pieces (52 ranges). Every 206 must carry the pinned Content-Range
#    total and ETag; complete pieces are kept on re-runs; stall-bounded, never time-bounded.
fetch_range_list "$DOWNLOAD_DIR/data_list.txt" "$JOBS"

# 4. Semantic validation: value policy (finite, |v| < 1 V, affine lattice with step in
#    [3.28890e-5, 3.28902e-5] V and every level within 0.01 step of it, >= 12 levels, top value
#    <= 50%, float32-exact <= 1%), and no two recordings byte-identical.
"${TOOL[@]}" inventory --download-dir "$DOWNLOAD_DIR" --recipe-dir "$RECIPE_DIR"

echo "[$(date -Is)] download done dataset=$DATASET_ID bytes=$(du -sb "$DOWNLOAD_DIR" | cut -f1)"
