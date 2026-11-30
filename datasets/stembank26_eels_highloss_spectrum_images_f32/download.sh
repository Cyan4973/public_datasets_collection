#!/usr/bin/env bash
# Fetch the 70 pinned high-loss EELS spectrum-image DM4 files of STEM-Bank-26
# (one per acquisition session, ~650 MB), the bucket's EELS inventory CSV and
# the arXiv 2610.36086 HTML page carrying the CC BY 4.0 availability sentence.
#
# Every DM4 is first checked with a HEAD on its /resolve/ URL (302 redirect,
# x-xet-hash and x-linked-size must equal the pins taken from the bucket tree
# API), then fetched through the same /resolve/ URL (re-resolved on every
# attempt; the signed CDN URL is never pinned), resumable (curl -C -) and
# stall-bounded, size-checked and fully validated (DM4 tag tree, single 3-D
# float32 2048-channel high-loss cube at 0.25 eV/channel, not the low-loss
# partner, finite non-degenerate values) before it is moved into place.
# Re-runs skip valid local files.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATASET_ID="stembank26_eels_highloss_spectrum_images_f32"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
PY="$RECIPE_DIR/scripts/stembank.py"
UA="openzl-public-datasets-acquisition/1.0"
INV_URL="https://huggingface.co/buckets/ghollyer/STEM-Bank-26/resolve/_archive_inventory/metric_csvs/eels_dispersion_ev_per_channel.csv"
LICENSE_URL="https://arxiv.org/html/2610.36086v1"

mkdir -p "$DOWNLOAD_DIR/dm4" "$DOWNLOAD_DIR/heads" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID dir=$DOWNLOAD_DIR"

python3 -I "$PY" selftest

fetch_small() {
  local url="$1" target="$2"
  curl --fail --silent --show-error --location --retry 5 --retry-delay 3 \
    --max-time 300 --max-filesize 5000000 --user-agent "$UA" \
    --output "$target.part" "$url"
  mv "$target.part" "$target"
}

fetch_small "$LICENSE_URL" "$DOWNLOAD_DIR/arxiv_2610.36086v1.html"
python3 -I "$PY" check-license "$DOWNLOAD_DIR/arxiv_2610.36086v1.html"
fetch_small "$INV_URL" "$DOWNLOAD_DIR/eels_dispersion_ev_per_channel.csv"
python3 -I "$PY" check-inventory "$DOWNLOAD_DIR/eels_dispersion_ev_per_channel.csv"

file_size() { stat -c %s "$1" 2>/dev/null || echo 0; }

total="$(python3 -I "$PY" pins | wc -l)"
count=0
while IFS=$'\t' read -r key name url size xet; do
  count=$((count + 1))
  target="$DOWNLOAD_DIR/dm4/$name"
  part="$target.part"
  if [[ -f "$target" ]]; then
    if [[ "$(file_size "$target")" == "$size" ]] && python3 -I "$PY" check-file "$target" "$key" >/dev/null; then
      echo "cache_hit $key ($count/$total)"
      continue
    fi
    echo "discarding invalid local copy of $key"
    rm -f "$target"
  fi
  head="$DOWNLOAD_DIR/heads/$key.txt"
  curl --silent --show-error --head --max-time 60 --retry 5 --retry-delay 3 \
    --user-agent "$UA" --output "$head" "$url"
  python3 -I "$PY" check-head "$head" "$key"
  for attempt in 1 2 3 4 5 6; do
    have="$(file_size "$part")"
    if (( have > size )); then
      echo "oversized partial $key ($have > $size); restarting"
      rm -f "$part"
      have=0
    fi
    (( have == size )) && break
    echo "fetch $key attempt=$attempt resume_from=$have size=$size ($count/$total)"
    if curl --fail --silent --show-error --location -C - \
        --retry 10 --retry-delay 5 --speed-limit 1024 --speed-time 120 \
        --user-agent "$UA" --output "$part" "$url"; then
      :
    else
      echo "curl exited $? for $key; retrying after pause"
      sleep $((attempt * 10))
    fi
  done
  if [[ "$(file_size "$part")" != "$size" ]]; then
    echo "ERROR: $key has $(file_size "$part") bytes, expected $size" >&2
    exit 1
  fi
  if ! python3 -I "$PY" check-file "$part" "$key"; then
    echo "ERROR: $key failed semantic validation; partial removed" >&2
    rm -f "$part"
    exit 1
  fi
  mv "$part" "$target"
done < <(python3 -I "$PY" pins)

if (( count != 70 )); then
  echo "ERROR: pin table yielded $count files, expected 70" >&2
  exit 1
fi
python3 -I "$PY" inventory --download-dir "$DOWNLOAD_DIR"
echo "[$(date -Is)] download done dataset=$DATASET_ID"
