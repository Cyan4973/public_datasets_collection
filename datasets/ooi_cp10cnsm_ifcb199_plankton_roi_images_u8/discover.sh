#!/usr/bin/env bash
# Author-time resolver for sources.tsv (metadata only: bin lists, bin JSON,
# .hdr text and HEAD sizes; no .roi/.adc payloads are fetched).
#
# 1. GET /api/list_bins?dataset=PioneerMABMoored, keep IFCB199 non-skipped bins
#    sorted by sample time (the CP10CNSM-00001 moored deployment, 2024-04..2025-04;
#    IFCB199's later 2025-10+ bins are shipboard underway samples in the
#    PioneerMABShipboard dataset and are not in this list), restricted to
#    2024-04-03 <= sample_time < 2025-03-29 (the last week before recovery is
#    degraded, see README).
# 2. Split the list into 36 evenly spaced windows starting at
#    round(k*(N-1)/35). In each window take the first bin whose API metadata
#    (instrument, primary_dataset, sample_type moored, depth 7 m, tags exactly
#    site_cp10cnsm+targetdepth_7m, size = hdr+adc+roi, ROIs <= 1.05 x triggers,
#    mean ROI <= 20,000 px) and .hdr camera/blob settings pass
#    scripts/ifcb.py check-meta; rejected bins are logged and skipped. If the
#    window is exhausted, search backward towards the previous pick.
# 3. Write sources.tsv in the recipe directory.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="ooi_cp10cnsm_ifcb199_plankton_roi_images_u8"
BASE="https://ifcb-data.oceanobservatories.org"
UA="openzl-public-datasets-ooi-ifcb-discover/1.0"
WORK="$DATA_ROOT/logs/$DATASET_ID/discover"
mkdir -p "$WORK"
exec > >(tee "$WORK/discover.log") 2>&1
PY="python3 -I $RECIPE_DIR/scripts/ifcb.py"

get() { curl --globoff --fail --silent --show-error --location --max-time 120 \
  --retry 5 --retry-delay 5 --retry-all-errors --user-agent "$UA" --output "$2" "$1"; }
head_len() { curl --globoff --fail --silent --show-error --location --head --max-time 60 \
  --retry 5 --retry-delay 5 --retry-all-errors --user-agent "$UA" "$1" \
  | tr -d '\r' | awk -F': ' 'tolower($1)=="content-length"{print $2}' | tail -1; }

get "$BASE/api/list_bins?dataset=PioneerMABMoored" "$WORK/list_bins_moored.json"
$PY candidates "$WORK/list_bins_moored.json" > "$WORK/candidates.tsv"
mapfile -t PIDS < <(cut -f1 "$WORK/candidates.tsv")
N=${#PIDS[@]}
echo "candidates=$N first=${PIDS[0]} last=${PIDS[$((N-1))]}"

OUT="$RECIPE_DIR/sources.tsv.part"
printf 'pid\ttimestamp_iso\tnum_images\tnum_triggers\thdr_bytes\tadc_bytes\troi_bytes\tbin_size\tpmta_trigger_threshold\tpmtb_trigger_threshold\ttarget_pid\n' > "$OUT"
prev_pick=-1
while IFS=$'\t' read -r start end; do
  target="${PIDS[$start]}"
  picked=""
  # forward through the window, then backward towards the previous pick
  order=()
  for ((i = start; i < end; i++)); do order+=("$i"); done
  for ((i = start - 1; i > prev_pick; i--)); do order+=("$i"); done
  for i in "${order[@]}"; do
    pid="${PIDS[$i]}"
    get "$BASE/api/bin/$pid" "$WORK/$pid.json"
    get "$BASE/data/$pid.hdr" "$WORK/$pid.hdr"
    adc_len="$(head_len "$BASE/data/$pid.adc")"
    roi_len="$(head_len "$BASE/data/$pid.roi")"
    if line="$($PY check-meta --pid "$pid" --bin-json "$WORK/$pid.json" --hdr "$WORK/$pid.hdr" \
        --adc-len "${adc_len:-0}" --roi-len "${roi_len:-0}")"; then
      printf '%s\t%s\n' "$line" "$target" >> "$OUT"
      picked="$pid"
      prev_pick="$i"
      break
    fi
  done
  [[ -n "$picked" ]] || { echo "no valid bin in window $start..$end" >&2; exit 1; }
  echo "window $start..$end target=$target picked=$picked"
done < <($PY targets --n "$N")
mv "$OUT" "$RECIPE_DIR/sources.tsv"
awk -F'\t' 'NR>1{n++; img+=$3; roi+=$7; tot+=$8} END{printf "bins=%d rois=%d roi_bytes=%d download_bytes=%d\n", n, img, roi, tot}' "$RECIPE_DIR/sources.tsv"
