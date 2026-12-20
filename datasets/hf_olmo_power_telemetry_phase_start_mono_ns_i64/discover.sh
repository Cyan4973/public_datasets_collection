#!/usr/bin/env bash
# One-off resource discovery (NOT part of the download/build path): lists the
# run directories of the pinned HF revision, fetches the Parquet footer of every
# runs/<run>/phases.parquet with HTTP suffix-range GETs, and regenerates
# pins.tsv (run, keep/exclude decision, size, LFS sha256, footer num_rows and
# start_mono_ns statistics). Run from anywhere; scratch goes to DISCOVER_DIR.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
HF_REPO="jacobmorrison/olmo-training-power-telemetry"
HF_REV="2059a97dfd04d855797ea50be0387cc35021c947"
DISCOVER_DIR="${DISCOVER_DIR:-/tmp/autocollect/hf_olmo_power_telemetry_phase_start_mono_ns_i64/discover}"
UA="openzl-public-datasets-olmo-phases/1.0"
mkdir -p "$DISCOVER_DIR/tree" "$DISCOVER_DIR/footers"

get() {  # url out
  curl --fail --silent --show-error --location --retry 5 --retry-delay 3 \
    --connect-timeout 30 --max-time 120 --user-agent "$UA" --output "$2" "$1"
}

# The recursive tree endpoint is capped at 1000 entries, so list runs/ and
# then each run directory separately.
get "https://huggingface.co/api/datasets/$HF_REPO/tree/$HF_REV/runs" "$DISCOVER_DIR/tree/runs.json"
python3 -I -c 'import json,sys; [print(e["path"].split("/")[-1]) for e in json.load(open(sys.argv[1])) if e["type"]=="directory"]' \
  "$DISCOVER_DIR/tree/runs.json" > "$DISCOVER_DIR/runs.txt"
while read -r run; do
  get "https://huggingface.co/api/datasets/$HF_REPO/tree/$HF_REV/runs/$run" "$DISCOVER_DIR/tree/$run.json"
  # Parquet footers of these files are a few KB; 256 KiB suffix covers them
  # (discover_pins.py fails if the footer is longer than the fetched tail).
  curl --fail --silent --show-error --location --retry 5 --retry-delay 3 --connect-timeout 30 \
    --max-time 120 --user-agent "$UA" -r -262144 --output "$DISCOVER_DIR/footers/$run.tail" \
    "https://huggingface.co/datasets/$HF_REPO/resolve/$HF_REV/runs/$run/phases.parquet"
done < "$DISCOVER_DIR/runs.txt"

python3 -I -B "$RECIPE_DIR/scripts/discover_pins.py" "$DISCOVER_DIR" "$RECIPE_DIR/pins.tsv"
