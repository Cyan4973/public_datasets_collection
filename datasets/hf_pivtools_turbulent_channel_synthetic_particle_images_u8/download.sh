#!/usr/bin/env bash
# Fetch the pinned PIVtools TurbulentChannel resources (LICENSE, dataset card,
# planar_clean frames B00001_A..B00050_B) from the Hugging Face dataset repo at
# a fixed git revision. Every file is checked against pins.tsv (size + sha256);
# TIFF frames are also structurally validated before they are kept.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATASET_ID="hf_pivtools_turbulent_channel_synthetic_particle_images_u8"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) ;; *) DATA_DIR="$REPO_ROOT/$DATA_DIR" ;; esac
DOWNLOAD_DIR="$DATA_DIR/downloads/$DATASET_ID"
LOG_DIR="$DATA_DIR/logs/$DATASET_ID"
PINS="$RECIPE_DIR/pins.tsv"
TOOL="$RECIPE_DIR/scripts/piv_frames.py"
REVISION="02ce80485cf859692126cc5f90fdc5b727608951"
BASE="https://huggingface.co/datasets/MTT69/TurbulentChannel/resolve/$REVISION"

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID revision=$REVISION"

# Liveness: one-byte range GET (follows the HF -> xet CDN redirect).
curl --fail --silent --show-error --location --max-time 60 --range 0-0 \
  --output /dev/null "$BASE/LICENSE"

kind_of() {
  case "$1" in
    LICENSE) echo license ;;
    README.md) echo card ;;
    *.tif) echo tif ;;
    *) echo "unexpected pinned path $1" >&2; exit 1 ;;
  esac
}

check() {
  python3 -I "$TOOL" check-file --path "$1" --size "$2" --sha256 "$3" --kind "$4"
}

n_ok=0
while IFS=$'\t' read -r repo_path size sha; do
  [[ -z "$repo_path" || "$repo_path" == \#* ]] && continue
  kind="$(kind_of "$repo_path")"
  target="$DOWNLOAD_DIR/$repo_path"
  part="$target.part"
  mkdir -p "$(dirname "$target")"
  if [[ -f "$target" && "${FORCE_DOWNLOAD:-0}" != "1" ]]; then
    if check "$target" "$size" "$sha" "$kind"; then
      n_ok=$((n_ok + 1))
      continue
    fi
    echo "existing $repo_path failed validation; refetching"
    rm -f "$target"
  fi
  if [[ -f "$part" ]] && (( $(stat -c %s "$part") > size )); then
    echo "oversized partial $part; discarding"
    rm -f "$part"
  fi
  if [[ ! -f "$part" ]] || (( $(stat -c %s "$part") < size )); then
    curl --fail --location --silent --show-error \
      --continue-at - --retry 10 --retry-delay 5 --retry-all-errors \
      --connect-timeout 30 --speed-limit 1024 --speed-time 120 \
      --user-agent "openzl-public-datasets/1.0" \
      --output "$part" "$BASE/$repo_path"
  fi
  if ! check "$part" "$size" "$sha" "$kind"; then
    echo "rejecting $repo_path: payload failed validation" >&2
    rm -f "$part"
    exit 1
  fi
  mv "$part" "$target"
  n_ok=$((n_ok + 1))
done < "$PINS"

expected="$(grep -vc '^#' "$PINS")"
if [[ "$n_ok" != "$expected" ]]; then
  echo "only $n_ok of $expected pinned resources validated" >&2
  exit 1
fi
echo "[$(date -Is)] download done dataset=$DATASET_ID files=$n_ok bytes=$(du -sb "$DOWNLOAD_DIR" | cut -f1)"
