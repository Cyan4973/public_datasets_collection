#!/usr/bin/env bash
# Independently re-derive every TIL probability map from the downloaded DICOM
# objects and check the samples, index rows and manifest totals.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="idc_tcga_sbu_til_inceptionv4_fractional_probability_map_u8"
SERIES_ID="til_probability_map_u8"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/verify.$RUN_TS.log" "$LOG_DIR/verify.latest.log") 2>&1
echo "[$(date -Is)] verify start dataset=$DATASET_ID"

python3 -I "$RECIPE_DIR/scripts/til_seg.py" selftest
python3 -I "$RECIPE_DIR/scripts/til_seg.py" verify \
  --pins "$RECIPE_DIR/sources.tsv" \
  --download-dir "$DATA_ROOT/downloads/$DATASET_ID" \
  --samples-dir "$DATA_ROOT/samples/$DATASET_ID/$SERIES_ID" \
  --index "$DATA_ROOT/index/$DATASET_ID/samples.jsonl" \
  --data-root "$DATA_ROOT"

python3 -I - "$RECIPE_DIR/manifest.toml" "$DATA_ROOT/index/$DATASET_ID/samples.jsonl" <<'PY'
import json
import sys
import tomllib

manifest = tomllib.load(open(sys.argv[1], "rb"))
rows = [json.loads(line) for line in open(sys.argv[2], encoding="utf-8") if line.strip()]
series = {s["id"]: s for s in manifest["series"]}
s = series["til_probability_map_u8"]
count, size = len(rows), sum(r["sample_size_bytes"] for r in rows)
if (s["sample_count"], s["total_size_bytes"]) != (count, size):
    raise SystemExit(f"FATAL: manifest sample_count/total_size_bytes {s['sample_count']}/{s['total_size_bytes']} != realized {count}/{size}")
sizes = sorted(r["value_count"] for r in rows)
if sizes[len(sizes) // 2] < 1000 or size < 100_000:
    raise SystemExit("FATAL: below acceptance floor")
print(f"manifest_check=ok samples={count} bytes={size} median_values={sizes[len(sizes)//2]}")
PY

echo "[$(date -Is)] verify done dataset=$DATASET_ID"
