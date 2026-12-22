#!/usr/bin/env bash
# Verify the LoRaWAN SNR samples: pinned md5 of local files, re-decode every per-pair file and
# re-derive each link through an independent (exact rational) conversion path, compare bytes,
# index rows, degeneracy checks and manifest totals, then cross-check every link against the
# separately published combined parquet file.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="uva_lorawan_campus_uplink_snr_quarter_db_i8"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/verify.$RUN_TS.log" "$LOG_DIR/verify.latest.log") 2>&1
echo "[$(date -Is)] verify start dataset=$DATASET_ID"

python3 -I -B "$RECIPE_DIR/scripts/selftest_minipq.py"

# pinned checksums of the local parquet files (no network)
python3 -I - "$RECIPE_DIR/resources.tsv" "$DATA_ROOT/downloads/$DATASET_ID" <<'PY'
import hashlib, os, sys
n = 0
for line in open(sys.argv[1], encoding="utf-8"):
    if not line.strip() or line.startswith("#"):
        continue
    name, _, size, md5, _, _, role = line.rstrip("\n").split("\t")
    if role not in ("link", "crosscheck"):
        continue
    path = os.path.join(sys.argv[2], name)
    h = hashlib.md5()
    with open(path, "rb") as fh:
        while block := fh.read(16 << 20):
            h.update(block)
    if os.path.getsize(path) != int(size) or h.hexdigest() != md5:
        raise SystemExit(f"{name}: local file does not match pinned size/md5")
    n += 1
print(f"local file checksums ok files={n}")
PY

python3 -I -B "$RECIPE_DIR/scripts/lorawan_snr.py" verify \
  --resources "$RECIPE_DIR/resources.tsv" \
  --downloads "$DATA_ROOT/downloads/$DATASET_ID" \
  --data-root "$DATA_ROOT" \
  --index "$DATA_ROOT/index/$DATASET_ID/samples.jsonl" \
  --stats "$DATA_ROOT/filtered/$DATASET_ID/ingest_stats.json" \
  --manifest "$RECIPE_DIR/manifest.toml"

echo "[$(date -Is)] verify done dataset=$DATASET_ID"
