#!/usr/bin/env bash
# Fetch the 36 pinned IFCB199 CP10CNSM moored bins (.hdr, .adc, .roi plus the
# bin API JSON) listed in sources.tsv from the OOI IFCB dashboard, and reject
# anything that is not a complete, internally consistent bin.
#
# The dashboard ignores HTTP Range, so partial files cannot be resumed: every
# file is fetched whole into a .part file (curl --retry restarts from zero),
# its length is checked against the pinned size, and only then renamed.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="ooi_cp10cnsm_ifcb199_plankton_roi_images_u8"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
BASE="https://ifcb-data.oceanobservatories.org"
UA="openzl-public-datasets-ooi-ifcb-download/1.0"
EXPECTED_BINS=36
EXPECTED_ROIS=64895
EXPECTED_BYTES=375526697   # sum of pinned hdr+adc+roi sizes (bin API "size")

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"
PY="python3 -I $RECIPE_DIR/scripts/ifcb.py"

# fetch_whole URL TARGET EXPECTED_SIZE ("" = any non-empty size)
fetch_whole() {
  local url="$1" target="$2" want="$3" part="$2.part" attempt got
  if [[ -f "$target" ]] && [[ -z "$want" || "$(stat -c %s "$target")" == "$want" ]]; then
    return 0
  fi
  rm -f "$target"
  for attempt in 1 2 3 4 5; do
    rm -f "$part"
    if curl --globoff --fail --silent --show-error --location \
        --retry 10 --retry-delay 5 --retry-all-errors \
        --connect-timeout 60 --speed-limit 1024 --speed-time 120 \
        --user-agent "$UA" --output "$part" "$url"; then
      got="$(stat -c %s "$part")"
      if [[ -n "$want" && "$got" == "$want" ]] || [[ -z "$want" && "$got" -gt 0 ]]; then
        mv "$part" "$target"
        return 0
      fi
      echo "size mismatch $url expected=${want:-any} got=$got (attempt $attempt)" >&2
    else
      echo "curl failed $url (attempt $attempt)" >&2
    fi
    sleep $((attempt * 10))
  done
  rm -f "$part"
  echo "giving up on $url" >&2
  return 1
}

PLAN="$DOWNLOAD_DIR/download_plan.tsv"
PLAN_TMP="$PLAN.part"
printf 'pid\tfilename\tsize_bytes\tsha256\turl\n' > "$PLAN_TMP"

bins=0
rois=0
total=0
while IFS=$'\t' read -r pid ts num_images num_triggers hdr_b adc_b roi_b bin_size _pa _pb _target; do
  [[ "$pid" != "pid" ]] || continue
  echo "bin $pid images=$num_images bytes=$bin_size"
  # Bin API JSON is refetched every run (small, not size-pinned) to re-confirm
  # dataset, site tag, depth and total size.
  rm -f "$DOWNLOAD_DIR/$pid.json"
  fetch_whole "$BASE/api/bin/$pid" "$DOWNLOAD_DIR/$pid.json" ""
  fetch_whole "$BASE/data/$pid.hdr" "$DOWNLOAD_DIR/$pid.hdr" "$hdr_b"
  fetch_whole "$BASE/data/$pid.adc" "$DOWNLOAD_DIR/$pid.adc" "$adc_b"
  fetch_whole "$BASE/data/$pid.roi" "$DOWNLOAD_DIR/$pid.roi" "$roi_b"
  if ! $PY check-bin --pid "$pid" --download-dir "$DOWNLOAD_DIR" --recipe-dir "$RECIPE_DIR"; then
    echo "semantic validation failed for $pid; removing its files" >&2
    rm -f "$DOWNLOAD_DIR/$pid".{hdr,adc,roi,json}
    exit 1
  fi
  for ext in hdr adc roi; do
    f="$DOWNLOAD_DIR/$pid.$ext"
    printf '%s\t%s\t%s\t%s\t%s\n' "$pid" "$pid.$ext" "$(stat -c %s "$f")" \
      "$(sha256sum "$f" | awk '{print $1}')" "$BASE/data/$pid.$ext" >> "$PLAN_TMP"
  done
  bins=$((bins + 1))
  rois=$((rois + num_images))
  total=$((total + hdr_b + adc_b + roi_b))
done < "$RECIPE_DIR/sources.tsv"

[[ "$bins" == "$EXPECTED_BINS" ]] || { echo "unexpected bin count $bins" >&2; exit 1; }
[[ "$rois" == "$EXPECTED_ROIS" ]] || { echo "unexpected ROI count $rois" >&2; exit 1; }
[[ "$total" == "$EXPECTED_BYTES" ]] || { echo "unexpected byte total $total" >&2; exit 1; }
mv "$PLAN_TMP" "$PLAN"
echo "[$(date -Is)] download done dataset=$DATASET_ID bins=$bins rois=$rois bytes=$total"
