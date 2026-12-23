#!/usr/bin/env bash
# Range-fetch /acquisition/running_wheel_signal_voltage[_new]/data (plus the
# HDF5 metadata needed to locate it, and the rotation timestamps its
# `timestamps` soft link points to, for validation) from the 28 pinned session
# NWB files of DANDI:000253 v0.240923.1441 (14 *_ogen.nwb) and DANDI:001191
# v0.260624.2038 (14 *_ecephys.nwb). Never fetches whole files (2.2-18.2 GB
# each, 279 GB in total); the supply-voltage rail, raw rotation data, LFP and
# every other series are never fetched.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="dandi_allen_openscope_npx_running_wheel_encoder_voltage_f64"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
API="https://api.dandiarchive.org/api/dandisets"
MAX_META_ROUNDS=40
JOBS="${JOBS:-8}"

mkdir -p "$DOWNLOAD_DIR/metadata" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

# shellcheck source=scripts/range_lib.sh
source "$RECIPE_DIR/scripts/range_lib.sh"
export PYTHONDONTWRITEBYTECODE=1
TOOL=(python3 "$RECIPE_DIR/scripts/wheel.py")

python3 "$RECIPE_DIR/scripts/selftest.py"

# 1. Live license, access status and full asset listings (with per-asset
#    metadata: identity, digests, contentUrl, subject, access) of both
#    published versions.
fetch_small "$API/000253/versions/0.240923.1441/" "$DOWNLOAD_DIR/metadata/000253_version.json" 2000000
fetch_small "$API/000253/versions/0.240923.1441/assets/?page_size=1000&order=path&metadata=true" \
  "$DOWNLOAD_DIR/metadata/000253_assets.json" 20000000
fetch_small "$API/001191/versions/0.260624.2038/" "$DOWNLOAD_DIR/metadata/001191_version.json" 2000000
fetch_small "$API/001191/versions/0.260624.2038/assets/?page_size=1000&order=path&metadata=true" \
  "$DOWNLOAD_DIR/metadata/001191_assets.json" 20000000
"${TOOL[@]}" check-metadata --download-dir "$DOWNLOAD_DIR" --recipe-dir "$RECIPE_DIR"

# 2. HDF5 metadata: superblock -> root -> acquisition -> signal voltage /
#    rotation groups -> data / timestamps headers, over 4 KiB blocks, fetching
#    each block the parser reports missing until every session resolves (the
#    2026-12-23 probe needed 5-27 blocks per file, 333 blocks = 1.4 MB in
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
  echo "metadata round=$round blocks=$(wc -l < "$DOWNLOAD_DIR/block_list.txt")"
  fetch_range_list "$DOWNLOAD_DIR/block_list.txt" "$JOBS" > "$LOG_DIR/meta_round_$round.log"
done
[ "$complete" = 1 ] || die "HDF5 metadata did not resolve within $MAX_META_ROUNDS rounds"

# 3. Exact contiguous spans: signal-voltage data (8 x N bytes) and rotation
#    timestamps (8 x N bytes) per session; 56 ranges, 191,825,280 bytes
#    (meta-plan already enforced every address pin). Every 206 must carry the
#    pinned Content-Range total and ETag; complete files are kept on re-runs.
fetch_range_list "$DOWNLOAD_DIR/data_list.txt" "$JOBS"

# 4. Semantic validation: value policy (finite, 0 <= v <= 5 V, every value on
#    the 0.0012903775 V ADC lattice with the common phase, >= 256 distinct
#    values, top-value share <= 0.80, float32-exact share <= 0.10) and the
#    ~60 Hz frame-clock policy on the timestamps; record every span's SHA-256.
"${TOOL[@]}" inventory --download-dir "$DOWNLOAD_DIR" --recipe-dir "$RECIPE_DIR"

echo "[$(date -Is)] download done dataset=$DATASET_ID bytes=$(du -sb "$DOWNLOAD_DIR" | cut -f1)"
