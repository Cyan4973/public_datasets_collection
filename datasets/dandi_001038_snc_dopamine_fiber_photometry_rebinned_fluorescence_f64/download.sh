#!/usr/bin/env bash
# Range-fetch /acquisition/FiberPhotometryResponseSeries/data (the raw 470 nm signal, one
# deflate chunk per file) plus the 4 KiB HDF5 metadata blocks needed to locate it, from the 130
# pinned session NWB files of DANDI:001038 version 0.261209.0921. Whole files (median 16 MB) are
# never fetched; the isosbestic 405 nm series, the 4 kHz Fluorescence stream, DfOverF and
# behaviour are never fetched.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="dandi_001038_snc_dopamine_fiber_photometry_rebinned_fluorescence_f64"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
MAX_META_ROUNDS=40
JOBS="${JOBS:-8}"

mkdir -p "$DOWNLOAD_DIR/metadata" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

# shellcheck source=scripts/range_lib.sh
source "$RECIPE_DIR/scripts/range_lib.sh"
export PYTHONDONTWRITEBYTECODE=1
TOOL=(python3 "$RECIPE_DIR/scripts/fp.py")

python3 "$RECIPE_DIR/scripts/selftest.py"

# 1. Live license / access of the published version, and its full asset listing with per-asset
#    metadata (identity, digests, S3 contentUrl, species). The published version is immutable;
#    check-metadata recomputes the cohort-balanced selection from the listing plus
#    series_census.tsv and requires it to equal sessions.tsv, field by field.
API="https://api.dandiarchive.org/api/dandisets/001038/versions/0.261209.0921"
fetch_small "$API/" "$DOWNLOAD_DIR/metadata/dandiset_version.json" 2000000
for page in 1 2; do
  fetch_small "$API/assets/?page_size=1000&order=path&metadata=true&page=$page" \
    "$DOWNLOAD_DIR/metadata/assets_page_$page.json" 30000000
done
"${TOOL[@]}" check-metadata --download-dir "$DOWNLOAD_DIR" --recipe-dir "$RECIPE_DIR"

# 2. HDF5 metadata: superblock -> root -> acquisition -> FiberPhotometryResponseSeries -> data /
#    starting_time headers and the chunk B-tree, over 4 KiB blocks of the pinned S3 blobs. Round 1
#    fetches the blocks pinned in sessions.tsv (7-12 per file in the 2026-12-25 walk); further
#    rounds fetch any block the parser reports missing. meta-plan stops on any re-shaped,
#    re-typed, re-filtered or re-described dataset, or a moved chunk, instead of guessing.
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

# 3. The data: one byte range per session holding its single deflate chunk. Every 206 must carry
#    Content-Range START-END/<pinned file size> and the pinned ETag (= DANDI etag); complete
#    files are kept on re-runs.
fetch_range_list "$DOWNLOAD_DIR/data_list.txt" "$JOBS"

# 4. Semantic validation: inflate every chunk to exactly rows x fibers x 8 bytes, de-interleave,
#    apply the value policy (only quiet-NaN bins as non-finite values, |v| <= 10), the
#    degenerate and duplicate rules, and record the SHA-256 of every chunk and trace.
"${TOOL[@]}" inventory --download-dir "$DOWNLOAD_DIR" --recipe-dir "$RECIPE_DIR"

echo "[$(date -Is)] download done dataset=$DATASET_ID bytes=$(du -sb "$DOWNLOAD_DIR" | cut -f1)"
