#!/usr/bin/env bash
# Re-decode every dose-influence member from LIVER.zip, byte-compare each
# sample against two pr extraction paths, cross-check BEAMINFO, and reject
# non-finite, non-positive, constant, duplicate or under-floor samples.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="gigadb_cort_liver_imrt_beamlet_dose_influence_f64"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/verify.$RUN_TS.log" "$LOG_DIR/verify.latest.log") 2>&1
echo "[$(date -Is)] verify start dataset=$DATASET_ID"

python3 "$RECIPE_DIR/scripts/cort_mat.py" verify \
  --archive "$DATA_ROOT/downloads/$DATASET_ID/LIVER.zip" \
  --samples-dir "$DATA_ROOT/samples/$DATASET_ID" \
  --index "$DATA_ROOT/index/$DATASET_ID/samples.jsonl" \
  --stats "$DATA_ROOT/filtered/$DATASET_ID/ingest_stats.json" \
  --data-root "$DATA_ROOT"

python3 - "$RECIPE_DIR/manifest.toml" "$DATA_ROOT/index/$DATASET_ID/samples.jsonl" <<'PY'
import json
import sys
import tomllib

manifest = tomllib.load(open(sys.argv[1], "rb"))
rows = [json.loads(line) for line in open(sys.argv[2], encoding="utf-8") if line.strip()]
for series in manifest["series"]:
    mine = [r for r in rows if r["series_id"] == series["id"]]
    count, size = len(mine), sum(r["sample_size_bytes"] for r in mine)
    if count != series["sample_count"] or size != series["total_size_bytes"]:
        raise SystemExit(
            f"FATAL: manifest {series['id']} claims {series['sample_count']} samples / "
            f"{series['total_size_bytes']} bytes, realized {count} / {size}"
        )
    print(f"manifest_scope=ok series={series['id']} samples={count} bytes={size}")
PY

echo "[$(date -Is)] verify done dataset=$DATASET_ID"
