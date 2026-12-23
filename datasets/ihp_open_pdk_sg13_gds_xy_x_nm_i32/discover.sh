#!/usr/bin/env bash
# Metadata-only discovery: fetch the pinned git tree listing of IHP-Open-PDK
# (one unauthenticated API call, ~2.7 MB JSON) and regenerate sources.tsv.
# Not needed for download/build; documents how sources.tsv was resolved.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
DATASET_ID="ihp_open_pdk_sg13_gds_xy_x_nm_i32"
COMMIT="e73adb4045731ddec21634146d536380057f6a26"
OUT_DIR="$REPO_ROOT/$DATA_DIR/discovery/$DATASET_ID"
LOG_DIR="$REPO_ROOT/$DATA_DIR/logs/$DATASET_ID"

mkdir -p "$OUT_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/discover.$RUN_TS.log" "$LOG_DIR/discover.latest.log") 2>&1
echo "[$(date -Is)] discovery start dataset=$DATASET_ID commit=$COMMIT"

curl --fail --silent --show-error --location --retry 5 --retry-delay 2 \
  --max-time 180 --user-agent "openzl-public-datasets-ihp-pdk-discovery/1.0" \
  --output "$OUT_DIR/tree.json.part" \
  "https://api.github.com/repos/IHP-GmbH/IHP-Open-PDK/git/trees/$COMMIT?recursive=1"
mv "$OUT_DIR/tree.json.part" "$OUT_DIR/tree.json"

python3 "$RECIPE_DIR/scripts/select_sources.py" "$OUT_DIR/tree.json" "$OUT_DIR/sources.tsv"
if cmp -s "$OUT_DIR/sources.tsv" "$RECIPE_DIR/sources.tsv"; then
  echo "sources.tsv matches committed selection"
else
  echo "sources.tsv differs from committed selection: $OUT_DIR/sources.tsv" >&2
  exit 1
fi
echo "[$(date -Is)] discovery done"
