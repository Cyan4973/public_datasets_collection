#!/usr/bin/env bash
# Range-fetch the deflate chunks of 'Fish heading/data' and 'Fish heading/timestamps'
# (plus the HDF5 metadata needed to locate them) from all 89 session NWB files
# of the published DANDI:000485 and DANDI:000888 versions 0.241014.2127.
# Whole files (3.13 GB) are never fetched; Chamber position, Cumulative tail
# angle and the experimental-information series are never fetched.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="dandi_haesemeyer_zebrafish_plaid_fish_heading_f64"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
VERSION="0.241014.2127"
MAX_META_ROUNDS=80
JOBS="${JOBS:-8}"

mkdir -p "$DOWNLOAD_DIR/metadata" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

# shellcheck source=scripts/range_lib.sh
source "$RECIPE_DIR/scripts/range_lib.sh"
export PYTHONDONTWRITEBYTECODE=1
TOOL=(python3 "$RECIPE_DIR/scripts/heading.py")

python3 "$RECIPE_DIR/scripts/selftest.py"

# 1. Live license, access status and the full asset listing (one page, with
#    per-asset metadata: identity, digests, contentUrl, subject, species,
#    session) of both dandiset versions. All 37 + 52 assets are kept.
for dandiset in 000485 000888; do
  api="https://api.dandiarchive.org/api/dandisets/$dandiset/versions/$VERSION"
  fetch_small "$api/" "$DOWNLOAD_DIR/metadata/$dandiset/dandiset_version.json" 2000000
  fetch_small "$api/assets/?page_size=1000&order=path&metadata=true" \
    "$DOWNLOAD_DIR/metadata/$dandiset/assets_listing.json" 20000000
done
"${TOOL[@]}" check-metadata --download-dir "$DOWNLOAD_DIR" --recipe-dir "$RECIPE_DIR"

# 2. HDF5 metadata: superblock -> root -> processing -> Recorded behavior data
#    -> Heading -> Fish heading -> data / timestamps headers and their chunk
#    B-trees, over 4 KiB blocks of the pinned S3 blobs, fetching each block the
#    parser reports missing until every session resolves (the 2026-12-21 probe
#    needed 23-31 blocks per file, 2,343 blocks = 9.6 MB, in 31 rounds).
#    meta-plan stops on any re-shaped, re-typed, re-filtered or re-described
#    dataset or any moved pin instead of guessing.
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

# 3. Chunk runs: the deflate chunks of data and timestamps, coalesced into
#    byte runs (gaps <= 64 KiB merged); 244 ranges, 252,603,776 bytes in the
#    2026-12-21 plan. Every 206 must carry the pinned Content-Range total and
#    ETag; complete files are kept on re-runs.
fetch_range_list "$DOWNLOAD_DIR/data_list.txt" "$JOBS"

# 4. Semantic validation: inflate every chunk, apply the value policy (only
#    0x7ff8000000000000 NaN, no Inf, finite headings in [0, 2*pi), NaN share
#    <= 0.50, >= 1000 distinct values) and the 250 Hz frame-clock policy;
#    record the SHA-256 of every run and decoded vector.
"${TOOL[@]}" inventory --download-dir "$DOWNLOAD_DIR" --recipe-dir "$RECIPE_DIR"

echo "[$(date -Is)] download done dataset=$DATASET_ID bytes=$(du -sb "$DOWNLOAD_DIR" | cut -f1)"
