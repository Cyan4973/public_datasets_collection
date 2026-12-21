#!/usr/bin/env bash
# Re-check the pinned download hashes, then independently re-derive every
# market block from deltas.parquet (itertools.groupby segmentation,
# decimal-string 2 dp check, timestamp order), byte-compare all samples,
# recompute every index field from the stored float64 bytes, reject
# degenerate / duplicate / stray samples and check the manifest counts.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATASET_ID="marketlens_polymarket_btc5m_lob_delta_size_price_f64"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in
  /*) DATA_ROOT="$DATA_DIR" ;;
  *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;;
esac
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/verify.$RUN_TS.log" "$LOG_DIR/verify.latest.log") 2>&1
echo "[$(date -Is)] verify start dataset=$DATASET_ID"

D="$DATA_ROOT/downloads/$DATASET_ID"
sha256sum --check --strict <<EOF
5796c8ceed13bc3021e141ae75e93be51f1fc385ef4ad0a05abedae9620ce6cf  $D/deltas.parquet
5bc119e26a3184968a518b624fb639e4e15d0c0d5f0a9b9ea714c6a4cf76dfd1  $D/markets.parquet
b2ab0c25544294c6913f1cc64ba000c1902022d9564de72444913b664363030d  $D/README.md
EOF
python3 -I -B "$RECIPE_DIR/scripts/selftest_olmopq.py"
python3 -I -B "$RECIPE_DIR/scripts/polymarket_size.py" verify --data-root "$DATA_ROOT" \
  --manifest "$RECIPE_DIR/manifest.toml"
echo "[$(date -Is)] verify done dataset=$DATASET_ID"
