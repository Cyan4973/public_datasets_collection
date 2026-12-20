#!/usr/bin/env bash
# Range-fetch /acquisition/pupil_diameter/{data,timestamps} (plus the HDF5
# metadata needed to locate them) from all 391 session NWB files of the
# published DANDI:000678 version 0.261020.0029. Never fetches whole files
# (8.1 GB); post_hoc_pupil_diameter, pupil_area, face/whisker energy, running
# speed, licks and rewards are never fetched.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="dandi_000678_mouse_pupil_diameter_f64"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
API="https://api.dandiarchive.org/api/dandisets/000678/versions/0.261020.0029"
MAX_META_ROUNDS=40
JOBS="${JOBS:-8}"

mkdir -p "$DOWNLOAD_DIR/metadata" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

# shellcheck source=scripts/range_lib.sh
source "$RECIPE_DIR/scripts/range_lib.sh"
export PYTHONDONTWRITEBYTECODE=1
TOOL=(python3 "$RECIPE_DIR/scripts/pupil.py")

python3 "$RECIPE_DIR/scripts/selftest.py"

# 1. Live license, access status and the full 391-asset listing with per-asset
#    metadata (identity, digests, contentUrl, subject, access) in one request.
fetch_small "$API/" "$DOWNLOAD_DIR/metadata/dandiset_version.json" 2000000
fetch_small "$API/assets/?page_size=1000&order=path&metadata=true" \
  "$DOWNLOAD_DIR/metadata/assets_listing.json" 20000000
"${TOOL[@]}" check-metadata --download-dir "$DOWNLOAD_DIR" --recipe-dir "$RECIPE_DIR"

# 2. HDF5 metadata: superblock -> root -> acquisition -> pupil_diameter ->
#    data / timestamps headers, over 4 KiB blocks, fetching each block the
#    parser reports missing until every session resolves (the 2026-12-19
#    probe needed 7-11 blocks per file, 3,479 blocks = 14.2 MB in total).
#    meta-plan stops on any chunked, filtered, reshaped or re-described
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

# 3. Exact contiguous spans: pupil_diameter/data (8 x N bytes) and
#    pupil_diameter/timestamps (8 x N bytes) per session; 782 ranges,
#    962,580,208 bytes (meta-plan already enforced every address pin). Every
#    206 must carry the pinned Content-Range total and ETag; complete files
#    are kept on re-runs.
fetch_range_list "$DOWNLOAD_DIR/data_list.txt" "$JOBS"

# 4. Semantic validation: value policy (no Inf, only quiet NaN, no negative
#    value, <= 1000 px, <= 20% failed-fit zeros, >= 1000 distinct values, 6-
#    decimal lattice) and the ~29.5 Hz frame-clock policy on the timestamps;
#    the two pinned failed-fit sessions (constant 0.0 traces) must instead be
#    >= 99% exact 0.0 and are logged as excluded; record the SHA-256 of every
#    span.
"${TOOL[@]}" inventory --download-dir "$DOWNLOAD_DIR" --recipe-dir "$RECIPE_DIR"

echo "[$(date -Is)] download done dataset=$DATASET_ID bytes=$(du -sb "$DOWNLOAD_DIR" | cut -f1)"
