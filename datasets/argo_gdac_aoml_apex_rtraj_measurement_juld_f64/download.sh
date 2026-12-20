#!/usr/bin/env bash
# Fetch the pinned AOML APEX (Argos) Rtraj files listed in download_plan.tsv.
set -euo pipefail

DATASET_ID="argo_gdac_aoml_apex_rtraj_measurement_juld_f64"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) BASE="$DATA_DIR" ;; *) BASE="$REPO_ROOT/$DATA_DIR" ;; esac
DOWNLOAD_DIR="$BASE/downloads/$DATASET_ID"
LOG_DIR="$BASE/logs/$DATASET_ID"
PLAN="$RECIPE_DIR/download_plan.tsv"
GDAC="https://data-argo.ifremer.fr/dac"
EXPECTED_FILES=923
EXPECTED_BYTES=663781848
mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1

echo "[$(date -Is)] download start dataset=$DATASET_ID plan=$PLAN"
# liveness: one-byte range GET on the first planned file
first="$(awk -F'\t' 'NR==2{print $1}' "$PLAN")"
curl -fsS -L --http1.1 -r 0-0 -o /dev/null --retry 5 --retry-delay 5 "$GDAC/$first"

n=0
total=0
fetched=0
while IFS=$'\t' read -r path wmo idx_date file_date size numrecs fver; do
  [[ "$path" == "path" ]] && continue
  n=$((n + 1))
  target="$DOWNLOAD_DIR/${wmo}_Rtraj.nc"
  if [[ -f "$target" ]] && (( $(stat -c %s "$target") == size )); then
    total=$((total + size))
    continue
  fi
  rm -f "$target"
  ok=0
  for attempt in 1 2 3 4 5; do
    if curl -fsS -L --http1.1 -C - --retry 10 --retry-delay 5 --retry-all-errors \
        --speed-limit 1024 --speed-time 120 -o "$target.part" "$GDAC/$path"; then
      ok=1
      break
    fi
    echo "retry $attempt for $path"
    sleep $((attempt * 10))
  done
  if (( ok == 0 )); then
    echo "FAILED download $path" >&2
    exit 1
  fi
  actual="$(stat -c %s "$target.part")"
  if (( actual != size )); then
    echo "size mismatch $path expected=$size actual=$actual (upstream file rewritten since the plan was pinned?)" >&2
    exit 1
  fi
  if [[ "$(head -c 3 "$target.part")" != "CDF" ]]; then
    echo "not a classic netCDF payload: $path" >&2
    exit 1
  fi
  mv "$target.part" "$target"
  total=$((total + size))
  fetched=$((fetched + 1))
  if (( fetched % 100 == 0 )); then
    echo "[$(date -Is)] progress files=$n fetched=$fetched bytes=$total"
  fi
  sleep 0.2  # be polite to the Ifremer GDAC
done < "$PLAN"

if (( n != EXPECTED_FILES || total != EXPECTED_BYTES )); then
  echo "plan totals mismatch files=$n/$EXPECTED_FILES bytes=$total/$EXPECTED_BYTES" >&2
  exit 1
fi
# semantic validation: netCDF schema, pinned DATE_UPDATE/numrecs, JULD units and fill
python3 -I -B "$RECIPE_DIR/scripts/argo_traj.py" validate-download \
  --download-dir "$DOWNLOAD_DIR" --plan "$PLAN"
echo "[$(date -Is)] download done dataset=$DATASET_ID files=$n bytes=$total"
