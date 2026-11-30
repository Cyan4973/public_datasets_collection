#!/usr/bin/env bash
# Fetch the 400 pinned UAV-SEAD .ulg flight logs listed in sources.tsv (complete
# files: ULog cannot be decoded from a byte prefix) plus the dataset card, from
# the Hugging Face dataset repo at a pinned revision. Resumable (curl -C -),
# stall-bounded rather than time-bounded. Each file must match its pinned size,
# its Git-LFS SHA-256, and start with the ULog magic.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
[[ "$DATA_DIR" = /* ]] || DATA_DIR="$REPO_ROOT/$DATA_DIR"
DATASET_ID="hf_uavsead_px4_actuator_controls_f32"
REVISION="b82785102cd780dc3b36e7d9053c2560fa606b09"
DOWNLOAD_DIR="$DATA_DIR/downloads/$DATASET_ID"
ULG_DIR="$DOWNLOAD_DIR/ulg"
LOG_DIR="$DATA_DIR/logs/$DATASET_ID"
UA="openzl-public-datasets-uavsead-download/1.0"
EXPECTED_FILES=400
EXPECTED_BYTES=3638319108
CARD_SHA256="e76f14dba2ff7b11121aecd7f3d59c94dcda17bc49d1ea1c105b32f2b221e439"

mkdir -p "$ULG_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID revision=$REVISION"

fetch() {  # url target
  local url="$1" target="$2"
  mkdir -p "$(dirname "$target")"
  curl --globoff --fail --silent --show-error --location \
    -C - --retry 10 --retry-delay 5 --retry-all-errors \
    --speed-limit 1024 --speed-time 120 \
    --user-agent "$UA" --output "$target.part" "$url"
  mv "$target.part" "$target"
}

# Dataset card (license evidence: CC BY 4.0), pinned by revision and checksum.
card="$DOWNLOAD_DIR/README.dataset_card.md"
if [[ ! -s "$card" ]]; then
  fetch "https://huggingface.co/datasets/jzx5496/uav-flight-anomaly-dataset/resolve/$REVISION/README.md" "$card"
fi
[[ "$(sha256sum "$card" | awk '{print $1}')" = "$CARD_SHA256" ]] || { echo "dataset card checksum mismatch" >&2; exit 1; }
grep -q '^license: cc-by-4.0' "$card" || { echo "dataset card lacks cc-by-4.0 license" >&2; exit 1; }

count=0
bytes=0
while IFS=$'\t' read -r flight_key repo_path size_bytes sha256 url; do
  [[ "$flight_key" != "flight_key" ]] || continue
  target="$ULG_DIR/${repo_path#ulg_files/}"
  if [[ -s "$target" && "$(stat -c %s "$target")" = "$size_bytes" ]]; then
    echo "cache_hit bytes=$size_bytes file=$repo_path"
  else
    rm -f "$target"
    part_size=0
    [[ -e "$target.part" ]] && part_size="$(stat -c %s "$target.part")"
    if [[ "$part_size" -gt "$size_bytes" ]]; then
      rm -f "$target.part"
      part_size=0
    fi
    if [[ "$part_size" = "$size_bytes" ]]; then
      echo "complete_part bytes=$size_bytes file=$repo_path"
      mv "$target.part" "$target"
    else
      echo "fetch bytes=$size_bytes resume_from=$part_size file=$repo_path"
      fetch "$url" "$target"
    fi
  fi
  actual_size="$(stat -c %s "$target")"
  if [[ "$actual_size" != "$size_bytes" ]]; then
    echo "size mismatch file=$repo_path expected=$size_bytes actual=$actual_size" >&2
    rm -f "$target"; exit 1
  fi
  if [[ "$(head -c 7 "$target" | od -An -tx1 | tr -d ' \n')" != "554c6f67011235" ]]; then
    echo "not a ULog file (bad magic): $repo_path" >&2
    rm -f "$target"; exit 1
  fi
  actual_sha="$(sha256sum "$target" | awk '{print $1}')"
  if [[ "$actual_sha" != "$sha256" ]]; then
    echo "SHA-256 mismatch file=$repo_path expected=$sha256 actual=$actual_sha" >&2
    rm -f "$target"; exit 1
  fi
  count=$((count + 1))
  bytes=$((bytes + size_bytes))
done < "$RECIPE_DIR/sources.tsv"

[[ "$count" = "$EXPECTED_FILES" ]] || { echo "unexpected file count $count" >&2; exit 1; }
[[ "$bytes" = "$EXPECTED_BYTES" ]] || { echo "unexpected byte total $bytes" >&2; exit 1; }
echo "[$(date -Is)] download done dataset=$DATASET_ID files=$count bytes=$bytes"
