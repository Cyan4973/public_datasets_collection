#!/usr/bin/env bash
# Check the pinned files, self-test the Parquet reader, then independently
# re-derive every sample and check bytes, index fields and manifest counts.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATASET_ID="hf_spr8480_core_msr_c1_residency_aperf_u64"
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

while IFS=$'\t' read -r family name size sha rows row_groups; do
  [[ "$family" == "family" || -z "$family" ]] && continue
  printf '%s  %s\n' "$sha" "$DOWNLOAD_DIR/$name" | sha256sum --check --status \
    || { echo "VERIFY FAILED: $name sha256 mismatch" >&2; exit 1; }
done < "$RECIPE_DIR/resources.tsv"
echo "pinned parquet files ok"

python3 -I -B "$RECIPE_DIR/scripts/selftest_sprpq.py"
python3 -I -B "$RECIPE_DIR/scripts/verify_samples.py" \
  --data-root "$DATA_ROOT" --recipe-dir "$RECIPE_DIR"
echo "[$(date -Is)] verify done dataset=$DATASET_ID"
