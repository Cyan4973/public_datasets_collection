#!/usr/bin/env bash
# Verify awsbc_btc_tx_virtual_size_vbytes_u16 from the pinned local downloads only (no network).
# Re-decodes every pinned partition, re-checks block completeness by slot placement and the (informational) file-order inversion count,
# re-derives each sample in on-chain order from the slot placement with struct packing, compares bytes, index fields (incl. stored-uint16
# min/max and SHA-256), drop counts, manifest totals and the acceptance floors, and rejects
# constant or degenerate samples (same missing-value policy as build: virtual_size > 65535
# dropped and counted, null virtual_size dropped and counted with a 0.1%/day fatal threshold,
# virtual_size < 60 or a null block_number/index fatal).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="awsbc_btc_tx_virtual_size_vbytes_u16"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/verify.$RUN_TS.log" "$LOG_DIR/verify.latest.log") 2>&1
echo "[$(date -Is)] verify start dataset=$DATASET_ID"

# Synthetic self-test of the pure-stdlib snappy / RLE / thrift / parquet INT64 decoding.
python3 -I -B "$RECIPE_DIR/scripts/selftest_btcpq.py"

python3 -I -B "$RECIPE_DIR/scripts/btcvsize.py" verify \
  --resources "$RECIPE_DIR/resources.tsv" \
  --downloads "$DATA_ROOT/downloads/$DATASET_ID" \
  --data-root "$DATA_ROOT" \
  --index "$DATA_ROOT/index/$DATASET_ID/samples.jsonl" \
  --stats "$DATA_ROOT/filtered/$DATASET_ID/ingest_stats.json" \
  --manifest "$RECIPE_DIR/manifest.toml"

echo "[$(date -Is)] verify done dataset=$DATASET_ID"
