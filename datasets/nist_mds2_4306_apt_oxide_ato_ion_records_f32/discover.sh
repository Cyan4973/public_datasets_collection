#!/usr/bin/env bash
# Documents how sources.tsv was resolved: fetch the NERDm record (RMM API) and
# the five HR experiment CSVs (small metadata only), then apply the selection
# rule in scripts/apt_ato.py discover. The result is written under
# $DATA_DIR/discovery/<id>/ and diffed against the committed sources.tsv.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
DATASET_ID="nist_mds2_4306_apt_oxide_ato_ion_records_f32"
DISC_DIR="$REPO_ROOT/$DATA_DIR/discovery/$DATASET_ID"
LOG_DIR="$REPO_ROOT/$DATA_DIR/logs/$DATASET_ID"

mkdir -p "$DISC_DIR" "$LOG_DIR"
exec > >(tee "$LOG_DIR/discover.latest.log") 2>&1
echo "[$(date -Is)] discover start dataset=$DATASET_ID"

curl -fsSL --max-time 120 --retry 3 -o "$DISC_DIR/rmm.json" \
  "https://data.nist.gov/rmm/records?@id=ark:/88434/mds2-4306"
for oxide in FeO Fe2O3 Fe3O4 NiO NiFe2O4; do
  curl -fsSL --max-time 60 --retry 3 -o "$DISC_DIR/$oxide-HR.csv" \
    "https://data.nist.gov/od/ds/mds2-4306/$oxide-HR.csv"
done

python3 "$RECIPE_DIR/scripts/apt_ato.py" discover \
  --rmm "$DISC_DIR/rmm.json" --csv-dir "$DISC_DIR" --out "$DISC_DIR/sources.tsv"

if cmp -s "$DISC_DIR/sources.tsv" "$RECIPE_DIR/sources.tsv"; then
  echo "discovered selection matches committed sources.tsv"
else
  echo "discovered selection differs from committed sources.tsv:" >&2
  diff "$RECIPE_DIR/sources.tsv" "$DISC_DIR/sources.tsv" >&2 || true
  exit 1
fi
echo "[$(date -Is)] discover done dataset=$DATASET_ID"
