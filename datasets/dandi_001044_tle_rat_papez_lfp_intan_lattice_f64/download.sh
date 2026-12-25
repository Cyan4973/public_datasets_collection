#!/usr/bin/env bash
# Range-fetch, from the 74 pinned DANDI:001044 (version 0.240905.0159) session NWB files (up to 5 evenly
# spaced sessions per rat, all 15 rats; see sessions.tsv), the HDF5 metadata blocks needed to locate the
# first '<kind>1' ElectricalSeries segment, plus the ONE compressed (600000, 1) chunk holding its column 2
# (electrode R_CA1). Whole files (16.8-783 MB each, 7.08 GB for the 74 pinned files) are never fetched.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="dandi_001044_tle_rat_papez_lfp_intan_lattice_f64"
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
TOOL=(python3 "$RECIPE_DIR/scripts/lfp.py")

python3 "$RECIPE_DIR/scripts/selftest.py"

# 1. Live license/access of the published version and its full asset listing (one page, 162 assets with
#    per-asset metadata). Every pinned asset (asset id, path, size, blob, dandi-etag, sha2-256, contentUrl,
#    participant, species) must be unchanged, and the selection rule must reproduce sessions.tsv.
API="https://api.dandiarchive.org/api/dandisets/001044/versions/0.240905.0159"
fetch_small "$API/" "$DOWNLOAD_DIR/metadata/dandiset_version.json" 2000000
fetch_small "$API/assets/?page_size=1000&order=path&metadata=true" \
  "$DOWNLOAD_DIR/metadata/assets_listing.json" 20000000
"${TOOL[@]}" check-metadata --download-dir "$DOWNLOAD_DIR" --recipe-dir "$RECIPE_DIR"

# 2. HDF5 metadata: superblock -> root -> acquisition/<rat>_<y>_<m>_<d>-<kind>1 (data, electrodes,
#    starting_time, chunk B-tree) and general/extracellular_ephys (electrodes table, R_CA1 group), over
#    64 KiB blocks fetched through the DANDI API download redirect (curl -L), each block the parser reports
#    missing, until every session resolves (the 2026-12-25 authoring walk needed 2-11 blocks per file,
#    about 19.3 MB for the 74 pinned files). meta-plan stops on any re-shaped, re-typed, re-filtered, re-labelled or moved
#    dataset or chunk instead of guessing.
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

# 3. One byte range per session: the stored (deflate level 4) R_CA1 column chunk, 1.4-2.0 MB each,
#    123,999,645 bytes for the 74 pinned chunks. Every 206 must carry Content-Range FROM-END/<pinned file
#    size> and the pinned ETag (= DANDI etag); .part files resume, complete chunks are kept on re-runs.
fetch_range_list "$DOWNLOAD_DIR/data_list.txt" "$JOBS"

# 4. Semantic validation: inflate every chunk to exactly 4,800,000 bytes, check the chunk SHA-256 pins
#    (once filled), apply the value policy (finite; every value exactly k * 0.195 in IEEE double; >= 1000
#    distinct values; <= 5% float32-exact; no value covering > 80%; no duplicates) and write
#    inventory.json and range_sha256.tsv.
"${TOOL[@]}" inventory --download-dir "$DOWNLOAD_DIR" --recipe-dir "$RECIPE_DIR"

echo "[$(date -Is)] download done dataset=$DATASET_ID bytes=$(du -sb "$DOWNLOAD_DIR" | cut -f1)"
