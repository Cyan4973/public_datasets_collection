#!/usr/bin/env bash
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="safecast_bgeigie_nano_cpm_u8"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"

mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/verify.$RUN_TS.log" "$LOG_DIR/verify.latest.log") 2>&1
echo "[$(date -Is)] verify start dataset=$DATASET_ID"

python3 -I "$RECIPE_DIR/scripts/safecast_cpm.py" verify \
  --repo-root "$REPO_ROOT" --data-dir "$DATA_DIR" --sources "$RECIPE_DIR/sources.tsv"

python3 -I - "$DATA_ROOT" "$RECIPE_DIR/manifest.toml" <<'EOF'
import json, sys, tomllib
from pathlib import Path
root, manifest = Path(sys.argv[1]), Path(sys.argv[2])
m = tomllib.loads(manifest.read_text())
rows = [json.loads(l) for l in (root / "index" / m["dataset_id"] / "samples.jsonl").read_text().splitlines() if l.strip()]
for s in m["series"]:
    rs = [r for r in rows if r["series_id"] == s["id"]]
    n, b = len(rs), sum(r["sample_size_bytes"] for r in rs)
    if (n, b) != (s["sample_count"], s["total_size_bytes"]):
        sys.exit(f"manifest {s['id']}: sample_count/total_size_bytes {s['sample_count']}/{s['total_size_bytes']} != realized {n}/{b}")
print(f"manifest counts match realized output ({len(rows)} samples)")
EOF

echo "[$(date -Is)] verify done dataset=$DATASET_ID"
