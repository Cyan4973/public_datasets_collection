#!/usr/bin/env bash
# Verify: re-check the licence evidence, then independently re-derive every
# onset sample from the local label CSVs (separate parser, no import of
# musicnet_labels.py) and check payloads, index, directory listing, floors,
# non-degeneracy and manifest totals.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="hf_musicnet_note_onset_sample_index_u32"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
export PYTHONDONTWRITEBYTECODE=1

mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/verify.$RUN_TS.log" "$LOG_DIR/verify.latest.log") 2>&1
echo "[$(date -Is)] verify start dataset=$DATASET_ID data_root=$DATA_ROOT"

python3 -I - "$DATA_ROOT/downloads/$DATASET_ID/evidence/datacite_zenodo_5120004.json" <<'PY'
import json, sys
a = json.load(open(sys.argv[1]))["data"]["attributes"]
ok = any(r.get("rightsIdentifier", "").lower() == "cc-by-4.0" for r in a.get("rightsList", []))
if not ok or a.get("doi", "").lower() != "10.5281/zenodo.5120004":
    raise SystemExit("VERIFY FAIL: DataCite evidence lacks cc-by-4.0 for 10.5281/zenodo.5120004")
print("licence_evidence_ok cc-by-4.0")
PY
python3 -I "$RECIPE_DIR/scripts/verify_onsets.py" "$DATA_ROOT" "$RECIPE_DIR/sources.tsv" "$RECIPE_DIR/manifest.toml"

echo "[$(date -Is)] verify done dataset=$DATASET_ID"
