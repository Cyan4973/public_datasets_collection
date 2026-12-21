#!/usr/bin/env bash
# Independently re-derive every sample from the local COG prefixes with a
# separate BigTIFF walker and LZW decoder (scripts/verify_samples.py, which
# does not import the build module), byte-compare, and re-check the -9999
# nodata policy, value bounds, fill/degeneracy guards, index fields and
# manifest totals. Also re-checks the saved rights record offline and the
# download receipts.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="fao_wapor3_l1_dekadal_relative_soil_moisture_permille_i16"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
mkdir -p "$LOG_DIR"

RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/verify.$RUN_TS.log" "$LOG_DIR/verify.latest.log") 2>&1
echo "[$(date -Is)] verify start dataset=$DATASET_ID"
export PYTHONDONTWRITEBYTECODE=1

python3 -I "$RECIPE_DIR/scripts/wapor_cog.py" check-rights "$DOWNLOAD_DIR/metadata/ckan_package_show.json"
# receipts: every prefix still has the sha256 recorded at download time
tail -n +2 "$DOWNLOAD_DIR/download_receipts.tsv" | while IFS=$'\t' read -r dekad code pbytes sha md5; do
  got="$(sha256sum "$DOWNLOAD_DIR/prefixes/$code.prefix" | cut -d' ' -f1)"
  [ "$got" = "$sha" ] || { echo "VERIFY FAILED: prefix $code sha256 changed since download" >&2; exit 1; }
done
python3 -I "$RECIPE_DIR/scripts/verify_samples.py" selftest
python3 -I "$RECIPE_DIR/scripts/verify_samples.py" "$RECIPE_DIR" "$DOWNLOAD_DIR" "$DATA_ROOT"
echo "[$(date -Is)] verify done dataset=$DATASET_ID"
