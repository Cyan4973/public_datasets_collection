#!/usr/bin/env bash
# Self-test the Parquet reader, then independently re-derive every sample from
# the pinned day files and check bytes, index, ingest stats and manifest counts.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATASET_ID="orfeo_hpc_net_interface_cumulative_bytes_recv_u64"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in
  /*) DATA_ROOT="$DATA_DIR" ;;
  *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;;
esac
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/verify.$RUN_TS.log" "$LOG_DIR/verify.latest.log") 2>&1
echo "[$(date -Is)] verify start dataset=$DATASET_ID"

while IFS=$'\t' read -r day name size sha; do
  [[ "$day" == "day" || -z "$day" ]] && continue
  printf '%s  %s\n' "$sha" "$DOWNLOAD_DIR/$name" | sha256sum --check --status \
    || { echo "VERIFY FAILED: $name sha256 mismatch" >&2; exit 1; }
done < "$RECIPE_DIR/resources.tsv"
echo "pinned day files ok"

python3 -I -B "$RECIPE_DIR/scripts/selftest_orfeopq.py"
python3 -I -B "$RECIPE_DIR/scripts/verify_samples.py" \
  --resources "$RECIPE_DIR/resources.tsv" \
  --downloads "$DOWNLOAD_DIR" \
  --data-root "$DATA_ROOT" \
  --manifest "$RECIPE_DIR/manifest.toml"
echo "[$(date -Is)] verify done dataset=$DATASET_ID"
