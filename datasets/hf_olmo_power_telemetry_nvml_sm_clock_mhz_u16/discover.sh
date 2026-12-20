#!/usr/bin/env bash
# One-off resource discovery (NOT part of the download/build path).
#   1. fetch catalog/runs.parquet (run selection is decided from its cluster,
#      architecture, telemetry_mode and notes columns, not from run names);
#   2. list runs/ and every run directory through the HF tree API (the
#      recursive endpoint caps at 1000 entries);
#   3. suffix-range GET the Parquet footer of every runs/<run>/gpu_telemetry_20hz.parquet;
#   4. regenerate pins.tsv (one row per run: decision, file size, LFS sha256,
#      footer length + sha256, num_rows, row groups) and chunks.tsv (exact byte
#      ranges of the node, gpu, t_mono_ns and sm_clock_mhz column chunks of every kept run,
#      dictionary page included).
# Scratch goes to DISCOVER_DIR. Chunk SHA-256 values in chunks.tsv are filled
# from the first successful download (see README).
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
HF_REPO="jacobmorrison/olmo-training-power-telemetry"
HF_REV="2059a97dfd04d855797ea50be0387cc35021c947"
DISCOVER_DIR="${DISCOVER_DIR:-/tmp/autocollect/hf_olmo_power_telemetry_nvml_sm_clock_mhz_u16/discover}"
UA="openzl-public-datasets-olmo-sm-clock/1.0"
mkdir -p "$DISCOVER_DIR/tree" "$DISCOVER_DIR/footers"

get() {  # url out [range]
  local range=()
  [[ $# -ge 3 ]] && range=(-r "$3")
  curl --fail --silent --show-error --location --retry 5 --retry-delay 3 \
    --connect-timeout 30 --max-time 180 --user-agent "$UA" "${range[@]}" --output "$2" "$1"
}

get "https://huggingface.co/datasets/$HF_REPO/resolve/$HF_REV/catalog/runs.parquet" "$DISCOVER_DIR/runs.parquet"
get "https://huggingface.co/api/datasets/$HF_REPO/tree/$HF_REV/runs" "$DISCOVER_DIR/tree/runs.json"
python3 -I -c 'import json,sys; [print(e["path"].split("/")[-1]) for e in json.load(open(sys.argv[1])) if e["type"]=="directory"]' \
  "$DISCOVER_DIR/tree/runs.json" > "$DISCOVER_DIR/runs.txt"
while read -r run; do
  get "https://huggingface.co/api/datasets/$HF_REPO/tree/$HF_REV/runs/$run" "$DISCOVER_DIR/tree/$run.json"
  # 256 KiB suffix; discover_pins.py fails if the footer is longer than the tail.
  get "https://huggingface.co/datasets/$HF_REPO/resolve/$HF_REV/runs/$run/gpu_telemetry_20hz.parquet" \
    "$DISCOVER_DIR/footers/$run.tail" "-262144"
done < "$DISCOVER_DIR/runs.txt"

python3 -I -B "$RECIPE_DIR/scripts/discover_pins.py" "$DISCOVER_DIR" "$RECIPE_DIR/pins.tsv" "$RECIPE_DIR/chunks.tsv"
