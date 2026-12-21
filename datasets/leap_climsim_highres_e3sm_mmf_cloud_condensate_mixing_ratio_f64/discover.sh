#!/usr/bin/env bash
# Regenerate selection.tsv: the deterministic timestep list with pinned
# per-file size, LFS sha256 and xet hash from the HF paths-info API at the
# pinned revision. Metadata only (one small POST request for 37 paths);
# download.sh re-checks the committed pins and never needs this script.
# The month folders hold more than 1000 entries (tree API pages at 1000 with a
# Link cursor), so paths are built from the 20-minute step lattice and
# confirmed by paths-info instead of walking the paginated tree listing.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATASET_ID="leap_climsim_highres_e3sm_mmf_cloud_condensate_mixing_ratio_f64"
REVISION="f8dda6917eea8e8e05d7037cbc18c240aa9af2a9"
PATHS_INFO_URL="https://huggingface.co/api/datasets/LEAP/ClimSim_high-res/paths-info/$REVISION"
WORK="${DISCOVER_TMP:-/tmp/autocollect/$DATASET_ID/discover}"
UA="openzl-public-datasets-climsim/1.0"
BATCH=100
export PYTHONDONTWRITEBYTECODE=1

mkdir -p "$WORK"
rm -f "$WORK"/paths_info_*.json "$WORK"/batch_*
python3 "$RECIPE_DIR/scripts/climsim_hr.py" plan --output "$WORK/planned_paths.txt"
split -l "$BATCH" -d -a 3 "$WORK/planned_paths.txt" "$WORK/batch_"
for batch in "$WORK"/batch_[0-9][0-9][0-9]; do
  n="${batch##*_}"
  sed -e 's#/#%2F#g' -e 's#^#paths=#' "$batch" | paste -sd '&' - | tr -d '\n' > "$batch.form"
  curl --fail --silent --show-error --retry 5 --retry-all-errors --max-time 120 \
    --user-agent "$UA" -X POST --data "@$batch.form" \
    --output "$WORK/paths_info_$n.json" "$PATHS_INFO_URL"
  sleep 0.5
done
python3 "$RECIPE_DIR/scripts/climsim_hr.py" pin --output "$RECIPE_DIR/selection.tsv" "$WORK"/paths_info_*.json
