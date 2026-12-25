#!/usr/bin/env bash
# Range-fetch, from the 11 pinned DANDI:002010 subject NWB files (sub-0577 ... sub-0594: the 3-electrode 05xx
# cohort, i.e. minus sub-0576, sub-0587, sub-0588), the HDF5 metadata blocks needed to locate /acquisition/ElectricalSeries/data plus the one
# contiguous byte run holding its leading deflate+shuffle chunks (the first 250.0 s at 5 kHz). Whole files
# (118-296 MB each) are never fetched; the 07xx/11xx/18xx/19xx subjects and sub-0576/0587/0588 are never touched.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="dandi_002010_vanderhorst_mouse_gait_emg_voltage_f64"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
MAX_META_ROUNDS=40
JOBS="${JOBS:-6}"

mkdir -p "$DOWNLOAD_DIR/metadata" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

# shellcheck source=scripts/range_lib.sh
source "$RECIPE_DIR/scripts/range_lib.sh"
export PYTHONDONTWRITEBYTECODE=1
TOOL=(python3 "$RECIPE_DIR/scripts/emg.py")

python3 "$RECIPE_DIR/scripts/selftest.py"

# 1. Live license/access and the full asset listing (one page, per-asset metadata) of the draft version.
#    The dandiset has no published version, so every pinned asset (asset id, path, size, blob, dandi-etag,
#    sha2-256, S3 contentUrl, participant, species) must still be listed unchanged; changes are fatal.
API="https://api.dandiarchive.org/api/dandisets/002010/versions/draft"
fetch_small "$API/" "$DOWNLOAD_DIR/metadata/dandiset_version.json" 2000000
fetch_small "$API/assets/?page_size=1000&order=path&metadata=true" \
  "$DOWNLOAD_DIR/metadata/assets_listing.json" 20000000
"${TOOL[@]}" check-metadata --download-dir "$DOWNLOAD_DIR" --recipe-dir "$RECIPE_DIR"

# 2. HDF5 metadata: superblock -> root -> acquisition/ElectricalSeries (data, starting_time, chunk B-tree)
#    and general/extracellular_ephys/electrodes (location, filtering), over 64 KiB blocks of the pinned S3
#    blobs, fetching each block the parser reports missing until every session resolves (the 2026-12-25
#    probe walk needed 4-6 blocks per file, 56 blocks = 3.67 MB in total). meta-plan stops on any re-shaped, re-typed,
#    re-filtered, re-labelled or moved dataset instead of guessing.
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

# 3. Leading runs: one contiguous byte range per session holding its leading ceil(1250000 / 416667) chunks
#    (3 chunks of (416667, 3)); 11 ranges, 82,312,456 bytes in the pinned plan.
#    Every 206 must carry Content-Range START-END/<pinned file size> and the pinned ETag (= DANDI etag);
#    complete range files are kept on re-runs.
fetch_range_list "$DOWNLOAD_DIR/data_list.txt" "$JOBS"

# 4. Semantic validation: unshuffle + inflate every leading chunk, check the chunk SHA-256 pins (once
#    filled), apply the value policy (finite; every emitted value exactly float64(shortest float32 decimal
#    of k * 10/32768 V); flatline; duplicates) and write inventory.json and
#    range_sha256.tsv.
"${TOOL[@]}" inventory --download-dir "$DOWNLOAD_DIR" --recipe-dir "$RECIPE_DIR"

echo "[$(date -Is)] download done dataset=$DATASET_ID bytes=$(du -sb "$DOWNLOAD_DIR" | cut -f1)"
