#!/usr/bin/env bash
# Independently re-derive every contenance sample from the local DBF member ranges and check the index.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="etalab_cadastre_parcel_contenance_area_m2_u32"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/verify.$RUN_TS.log" "$LOG_DIR/verify.latest.log") 2>&1
echo "[$(date -Is)] verify start dataset=$DATASET_ID"

python3 -I "$RECIPE_DIR/scripts/cadastre_contenance.py" verify \
  --data-root "$DATA_ROOT" --sources "$RECIPE_DIR/sources.tsv"

python3 - "$RECIPE_DIR/manifest.toml" "$DATA_ROOT/index/$DATASET_ID/samples.jsonl" <<'PY'
import json
import sys
import tomllib

manifest = tomllib.load(open(sys.argv[1], "rb"))
rows = [json.loads(line) for line in open(sys.argv[2], encoding="utf-8") if line.strip()]
series = [s for s in manifest["series"] if s.get("role") == "primary"]
assert len(series) == 1, "expected exactly one primary series"
s = series[0]
mine = [r for r in rows if r["series_id"] == s["id"]]
count, size = len(mine), sum(r["sample_size_bytes"] for r in mine)
if (count, size) != (s["sample_count"], s["total_size_bytes"]):
    raise SystemExit(f"manifest scope mismatch: realized samples={count} bytes={size}, "
                     f"manifest samples={s['sample_count']} bytes={s['total_size_bytes']}")
print(f"manifest_scope=ok samples={count} bytes={size}")
PY

echo "[$(date -Is)] verify done dataset=$DATASET_ID"
