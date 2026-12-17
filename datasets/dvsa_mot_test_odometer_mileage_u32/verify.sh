#!/usr/bin/env bash
# Independently re-derive every per-day test_mileage sample (raw zlib over all
# gzip members, manual line splitting, struct packing) and check bytes, index,
# missing-value accounting, date order, floors and manifest totals.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="dvsa_mot_test_odometer_mileage_u32"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
INPUT="$DATA_ROOT/downloads/$DATASET_ID/test_result_2010.txt.gz"
INPUT_BYTES=1018342757
INPUT_SHA256="b3a730544a67bcf4dc98c1f083e9292e1c64af876a656658049dc9aa3d9bde04"

mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/verify.$RUN_TS.log" "$LOG_DIR/verify.latest.log") 2>&1
echo "[$(date -Is)] verify start dataset=$DATASET_ID"

[[ "$(stat -c %s "$INPUT")" == "$INPUT_BYTES" ]] || { echo "FATAL: input size mismatch" >&2; exit 1; }
if [[ -n "$INPUT_SHA256" ]]; then
  printf '%s  %s\n' "$INPUT_SHA256" "$INPUT" | sha256sum --check --status \
    || { echo "FATAL: input sha256 mismatch" >&2; exit 1; }
  echo "input_checksum=ok"
fi

python3 -I "$RECIPE_DIR/scripts/verify_mileage.py" \
  --input "$INPUT" \
  --data-root "$DATA_ROOT" \
  --manifest "$RECIPE_DIR/manifest.toml" \
  --year 2010

echo "[$(date -Is)] verify done dataset=$DATASET_ID"
