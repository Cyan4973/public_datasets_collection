#!/usr/bin/env bash
# Independently re-derive every vehicle-day sample from the local windows and
# check bytes, index, dropped-day list, policy, degeneracy and manifest totals.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="hf_batterydigitaltwin_lfp_ev_bms_cell_voltage_mv_u16"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
WINDOWS_TSV="${WINDOWS_TSV:-$RECIPE_DIR/scripts/windows.tsv}"
MANIFEST="${MANIFEST:-$RECIPE_DIR/manifest.toml}"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/verify.$RUN_TS.log" "$LOG_DIR/verify.latest.log") 2>&1
echo "[$(date -Is)] verify start dataset=$DATASET_ID data_root=$DATA_ROOT"

printf '%s  %s\n' 98b45ea81164d1e1a1dd82255207053b15cd6c69d922a1c5cf3387ce604d4b74 "$DOWNLOAD_DIR/README.md" \
  | sha256sum --check --status || { echo "VERIFY FAILED: README.md (license) checksum mismatch" >&2; exit 1; }
while IFS=$'\t' read -r vehicle fname fsize lfs offset wlen wsha; do
  case "$vehicle" in ''|'#'*) continue ;; esac
  [ "$wsha" = "-" ] && continue
  printf '%s  %s\n' "$wsha" "$DOWNLOAD_DIR/windows/vehicle$vehicle.window.csv" | sha256sum --check --status \
    || { echo "VERIFY FAILED: window sha256 mismatch vehicle$vehicle" >&2; exit 1; }
done < "$WINDOWS_TSV"

python3 -I "$RECIPE_DIR/scripts/verify_cells.py" \
  --dataset-id "$DATASET_ID" \
  --data-root "$DATA_ROOT" \
  --windows "$WINDOWS_TSV" \
  --manifest "$MANIFEST" \
  --min-frames 360 \
  --min-distinct 20 \
  --max-top-share 0.5 \
  --min-samples "${MIN_SAMPLES:-100}"

echo "[$(date -Is)] verify done dataset=$DATASET_ID"
