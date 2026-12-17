#!/usr/bin/env bash
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="boem_ogora_completion_monthly_gas_volume_u32"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID"

DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
# Local-only: refuse to build from files that do not match the pins.
while IFS=$'\t' read -r name size _lm; do
  case "$name" in ''|'#'*) continue ;; esac
  f="$DOWNLOAD_DIR/$name"
  [ -f "$f" ] || { echo "FATAL: missing $f; run download.sh" >&2; exit 1; }
  [ "$(wc -c < "$f" | tr -d ' ')" = "$size" ] || { echo "FATAL: size mismatch for $f" >&2; exit 1; }
done < "$RECIPE_DIR/resources.tsv"
if [ -s "$RECIPE_DIR/checksums.sha256" ]; then
  ( cd "$DOWNLOAD_DIR" && sha256sum --check --strict --quiet "$RECIPE_DIR/checksums.sha256" )
  echo "sha256_pin=verified"
fi

python3 -I "$RECIPE_DIR/scripts/ogora.py" build \
  --pins "$RECIPE_DIR/resources.tsv" \
  --downloads "$DOWNLOAD_DIR" \
  --data-root "$DATA_ROOT"

echo "[$(date -Is)] build done dataset=$DATASET_ID"
