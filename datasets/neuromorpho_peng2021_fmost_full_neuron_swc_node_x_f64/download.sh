#!/usr/bin/env bash
# Fetch the 1,707 pinned Peng et al. 2021 Source-Version SWC files listed in
# sources.tsv from NeuroMorpho.Org, one file at a time, resumably, then
# validate each payload semantically (size, SWC syntax). Tree-topology
# defects are logged and left for build to exclude (at most 20 allowed).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) BASE="$DATA_DIR" ;; *) BASE="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="neuromorpho_peng2021_fmost_full_neuron_swc_node_x_f64"
DOWNLOAD_DIR="$BASE/downloads/$DATASET_ID"
SWC_DIR="$DOWNLOAD_DIR/swc"
LOG_DIR="$BASE/logs/$DATASET_ID"
UA="openzl-public-datasets-neuromorpho-peng2021/1.0"
EXPECTED_FILES=1707
EXPECTED_BYTES=439864922

mkdir -p "$SWC_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

fetch_one() {
  local url="$1" target="$2" size="$3" attempt
  for attempt in 1 2 3 4; do
    if [[ -f "$target.part" ]] && (( $(stat -c %s "$target.part") >= size )); then
      rm -f "$target.part"
    fi
    if curl --globoff --fail --silent --show-error --location \
        --continue-at - --retry 10 --retry-delay 5 --retry-all-errors \
        --connect-timeout 60 --speed-limit 512 --speed-time 120 \
        --max-filesize 20000000 --user-agent "$UA" \
        --output "$target.part" "$url"; then
      if [[ "$(stat -c %s "$target.part")" == "$size" ]]; then
        mv "$target.part" "$target"
        return 0
      fi
      echo "size mismatch after fetch: $(stat -c %s "$target.part") != $size for $url" >&2
      rm -f "$target.part"
    fi
    echo "retrying ($attempt) $url" >&2
    sleep $((attempt * 20))
  done
  return 1
}

count=0
fetched=0
failed=0
total=0
while IFS=$'\t' read -r neuron_id neuron_name size_bytes etag last_modified url sha256; do
  [[ "$neuron_id" == "neuron_id" ]] && continue
  [[ "$neuron_name" =~ ^[A-Za-z0-9_.-]+$ ]] || { echo "bad neuron_name $neuron_name" >&2; exit 1; }
  [[ "$url" == "https://neuromorpho.org/dableFiles/peng/Source-Version/$neuron_name.swc" ]] \
    || { echo "unexpected url $url" >&2; exit 1; }
  target="$SWC_DIR/$neuron_name.swc"
  count=$((count + 1))
  total=$((total + size_bytes))
  if [[ -f "$target" && "$(stat -c %s "$target")" == "$size_bytes" ]]; then
    continue
  fi
  rm -f "$target"
  if fetch_one "$url" "$target" "$size_bytes"; then
    fetched=$((fetched + 1))
    (( fetched % 100 == 0 )) && echo "[$(date -Is)] fetched=$fetched of $count seen"
  else
    echo "FAILED $neuron_id $neuron_name" >&2
    failed=$((failed + 1))
  fi
  sleep 0.3
done < "$RECIPE_DIR/sources.tsv"

echo "files=$count fetched_this_run=$fetched failed=$failed declared_bytes=$total"
[[ "$failed" == 0 ]] || { echo "some files failed; re-run download.sh to resume" >&2; exit 1; }
[[ "$count" == "$EXPECTED_FILES" ]] || { echo "unexpected file count $count" >&2; exit 1; }
[[ "$total" == "$EXPECTED_BYTES" ]] || { echo "unexpected declared byte total $total" >&2; exit 1; }

python3 -I "$RECIPE_DIR/scripts/peng_swc.py" validate-downloads \
  --repo-root "$REPO_ROOT" --data-dir "$DATA_DIR" --sources "$RECIPE_DIR/sources.tsv"

echo "[$(date -Is)] download done dataset=$DATASET_ID files=$count bytes=$total"
