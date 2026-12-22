#!/usr/bin/env bash
# Independently re-read every pinned response, re-apply the coverage and
# degeneracy policy, compare every stored byte, and check manifest totals
# against the realized index.
set -euo pipefail

DATASET_ID="earthscope_mustang_ta_bhz_noise_pdf_hits_u16"
REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DL_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/verify.$RUN_TS.log" "$LOG_DIR/verify.latest.log") 2>&1
echo "[$(date -Is)] verify start dataset=$DATASET_ID"

python3 -I "$RECIPE_DIR/scripts/mustang_pdf.py" selftest
python3 -I "$RECIPE_DIR/scripts/mustang_pdf.py" verify \
  --selection "$RECIPE_DIR/selection.tsv" \
  --downloads "$DL_DIR" \
  --data-root "$DATA_ROOT"

python3 -I - "$RECIPE_DIR/manifest.toml" "$DATA_ROOT/index/$DATASET_ID/samples.jsonl" <<'PY'
import json, sys, tomllib
manifest = tomllib.load(open(sys.argv[1], "rb"))
rows = [json.loads(line) for line in open(sys.argv[2], encoding="utf-8") if line.strip()]
for series in manifest["series"]:
    mine = [r for r in rows if r["series_id"] == series["id"]]
    count, size = len(mine), sum(r["sample_size_bytes"] for r in mine)
    if (count, size) != (series["sample_count"], series["total_size_bytes"]):
        sys.exit(f"manifest {series['id']}: declared {series['sample_count']}/{series['total_size_bytes']} realized {count}/{size}")
    for r in mine:
        if (r["numeric_kind"], r["bit_width"]) != (series["numeric_kind"], series["bit_width"]):
            sys.exit(f"{r['sample_path']}: dtype differs from manifest")
    print(f"manifest totals ok: {series['id']} samples={count} bytes={size}")
if len(rows) != sum(s["sample_count"] for s in manifest["series"]):
    sys.exit("index rows outside the declared series")
PY

echo "[$(date -Is)] verify done dataset=$DATASET_ID"
