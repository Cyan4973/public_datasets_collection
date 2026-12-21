#!/usr/bin/env bash
# Independently re-derive every sample (bzip2 CLI + byte splitting + regex
# parsing + struct packing) and check bytes, index, missing-value accounting,
# month retention, degeneracy and manifest totals.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="nrel_oedi_eagle_hpc_job_wallclock_runtime_s_u32"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
CSV_BZ2="$DATA_ROOT/downloads/$DATASET_ID/eagle_data.csv.bz2"
CSV_BYTES=115605724
# Keep in sync with download.sh.
CSV_SHA256="bbe92544cd1de97d000bd550adc2083848407f55b1ce23c77faa4f0c8325a456"

mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/verify.$RUN_TS.log" "$LOG_DIR/verify.latest.log") 2>&1
echo "[$(date -Is)] verify start dataset=$DATASET_ID"

[[ "$(stat -c %s "$CSV_BZ2")" == "$CSV_BYTES" ]] || { echo "FATAL: $CSV_BZ2 size mismatch" >&2; exit 1; }
if [[ -n "$CSV_SHA256" ]]; then
  printf '%s  %s\n' "$CSV_SHA256" "$CSV_BZ2" | sha256sum --check --status \
    || { echo "FATAL: $CSV_BZ2 sha256 mismatch" >&2; exit 1; }
  echo "archive_checksum=ok"
fi

python3 -I "$RECIPE_DIR/scripts/verify_eagle.py" \
  --csv-bz2 "$CSV_BZ2" --data-root "$DATA_ROOT" --manifest "$RECIPE_DIR/manifest.toml"

echo "[$(date -Is)] verify done dataset=$DATASET_ID"
