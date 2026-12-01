#!/usr/bin/env bash
# Fetch the pinned FPP-ML-Bench resources from the Hugging Face dataset repo
# aharoon/fpp-ml-bench at a fixed git revision: the dataset card (licence
# evidence) and fringe frames A_0, A_25 and A_43 of every object/viewpoint
# under fpp_synthetic_dataset/ (900 PNGs, 282,754,408 bytes). Every file is
# checked against pins.tsv (size + SHA-256 = HF LFS oid / x-linked-etag);
# PNGs must also carry a 960x960 8-bit grayscale non-interlaced IHDR and the
# card must still declare 'license: mit'. Resumable; safe to re-run.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATASET_ID="hf_fppmlbench_virtus_fringe_projection_images_u8"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) ;; *) DATA_DIR="$REPO_ROOT/$DATA_DIR" ;; esac
DOWNLOAD_DIR="$DATA_DIR/downloads/$DATASET_ID"
LOG_DIR="$DATA_DIR/logs/$DATASET_ID"
PINS="$RECIPE_DIR/pins.tsv"
TOOL="$RECIPE_DIR/scripts/fpp_frames.py"
REVISION="4b4a095c2e8018a19dced96d5f8991c1b10ce874"
BASE="https://huggingface.co/datasets/aharoon/fpp-ml-bench/resolve/$REVISION"
UA="openzl-public-datasets-fppmlbench/1.0"
export PYTHONDONTWRITEBYTECODE=1

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID revision=$REVISION"

# Liveness: one-byte range GET (follows the HF 302 to the CDN).
curl --fail --silent --show-error --location --max-time 60 --range 0-0 \
  --user-agent "$UA" --output /dev/null "$BASE/README.md"

check() {
  python3 -I "$TOOL" check-file "$1" "$2" "$3" "$4"
}

n_ok=0
n_fetched=0
while IFS=$'\t' read -r repo_path size sha; do
  [[ -z "$repo_path" || "$repo_path" == \#* ]] && continue
  case "$repo_path" in
    README.md) kind=card ;;
    fpp_synthetic_dataset/*/A*/A_*.png) kind=png ;;
    *) echo "FATAL: unexpected pinned path $repo_path" >&2; exit 1 ;;
  esac
  target="$DOWNLOAD_DIR/$repo_path"
  part="$target.part"
  mkdir -p "$(dirname "$target")"
  if [[ -f "$target" ]]; then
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
  attempt=0
  while [[ ! -f "$part" ]] || (( $(stat -c %s "$part") < size )); do
    attempt=$((attempt + 1))
    if (( attempt > 5 )); then
      echo "FATAL: $repo_path still incomplete after 5 attempts; re-run to resume" >&2
      exit 1
    fi
    curl --fail --location --silent --show-error \
      --continue-at - --retry 10 --retry-delay 5 --retry-all-errors \
      --connect-timeout 30 --speed-limit 1024 --speed-time 120 \
      --user-agent "$UA" --output "$part" "$BASE/$repo_path" \
      || { echo "curl exited non-zero for $repo_path (attempt $attempt)"; sleep 5; }
  done
  if ! check "$part" "$size" "$sha" "$kind"; then
    echo "FATAL: rejecting $repo_path: payload failed validation" >&2
    rm -f "$part"
    exit 1
  fi
  mv "$part" "$target"
  n_ok=$((n_ok + 1))
  n_fetched=$((n_fetched + 1))
  if (( n_fetched % 100 == 0 )); then
    echo "fetched=$n_fetched validated=$n_ok"
  fi
done < "$PINS"

expected="$(grep -vc '^#' "$PINS")"
if [[ "$n_ok" != "$expected" ]]; then
  echo "FATAL: only $n_ok of $expected pinned resources validated" >&2
  exit 1
fi
echo "[$(date -Is)] download done dataset=$DATASET_ID files=$n_ok fetched_this_run=$n_fetched bytes=$(du -sb "$DOWNLOAD_DIR" | cut -f1)"
