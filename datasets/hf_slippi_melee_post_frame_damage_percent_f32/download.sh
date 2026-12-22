#!/usr/bin/env bash
# Fetch the 1,199 pinned Slippi replays listed in sources.tsv (complete .slp
# files: the raw event stream interleaves all ports and fields, so no byte
# range holds just the post-frame percent field) plus the HF dataset card (CC0 evidence),
# from erickfm/slippi-public-dataset-v3.7 at a pinned revision. Resumable
# (curl -C -), stall-bounded rather than time-bounded. Each file must match its
# pinned size and Git-LFS SHA-256 and start with the Slippi UBJSON header
# '{U\x03raw[$U#l', and none may be one of the 1,200 replays of the accepted
# stick-X recipe (excluded_stick_x_sources.tsv). Files are stored under their
# SHA-256 so local paths carry no player tags.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
[[ "$DATA_DIR" = /* ]] || DATA_DIR="$REPO_ROOT/$DATA_DIR"
DATASET_ID="hf_slippi_melee_post_frame_damage_percent_f32"
REVISION="c82be5f6e43f3388555cfe0cf8652580601f396d"
DOWNLOAD_DIR="$DATA_DIR/downloads/$DATASET_ID"
SLP_DIR="$DOWNLOAD_DIR/slp"
LOG_DIR="$DATA_DIR/logs/$DATASET_ID"
UA="openzl-public-datasets-slippi-download/1.0"
EXPECTED_FILES=1199
EXPECTED_BYTES=2839178162
CARD_SHA256="70d989a4f9cdf447f0a12d9e11436dfaa1cade562dd9103a07e4756d86252368"
SLP_MAGIC="7b55037261775b2455236c"   # '{U\x03raw[$U#l'

mkdir -p "$SLP_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID revision=$REVISION"

fetch() {  # url target
  local url="$1" target="$2"
  curl --globoff --fail --silent --show-error --location \
    -C - --retry 10 --retry-delay 5 --retry-all-errors \
    --speed-limit 1024 --speed-time 120 \
    --user-agent "$UA" --output "$target.part" "$url"
  mv "$target.part" "$target"
}

# Dataset card (license evidence: cc0-1.0 + altf4's CC0 dedication), pinned.
card="$DOWNLOAD_DIR/README.dataset_card.md"
if [[ ! -s "$card" ]]; then
  fetch "https://huggingface.co/datasets/erickfm/slippi-public-dataset-v3.7/resolve/$REVISION/README.md" "$card"
fi
[[ "$(sha256sum "$card" | awk '{print $1}')" = "$CARD_SHA256" ]] || { echo "dataset card checksum mismatch" >&2; rm -f "$card"; exit 1; }
grep -q '^license: cc0-1.0' "$card" || { echo "dataset card lacks cc0-1.0 license" >&2; exit 1; }
grep -q 'CC0 Licensed' "$card" || { echo "dataset card lacks the CC0 dedication quote" >&2; exit 1; }

# Disjointness from the accepted stick-X replay set, checked before any fetch.
overlap="$(cut -f4 "$RECIPE_DIR/excluded_stick_x_sources.tsv" | tail -n +2 | sort | comm -12 - <(cut -f4 "$RECIPE_DIR/sources.tsv" | tail -n +2 | sort) | wc -l)"
[[ "$overlap" = "0" ]] || { echo "sources.tsv overlaps the stick-X replays ($overlap files)" >&2; exit 1; }

count=0
bytes=0
while IFS=$'\t' read -r replay_key repo_path size_bytes sha256 url; do
  [[ "$replay_key" != "replay_key" ]] || continue
  target="$SLP_DIR/$sha256.slp"
  if [[ -s "$target" && "$(stat -c %s "$target")" = "$size_bytes" ]]; then
    :
  else
    rm -f "$target"
    part_size=0
    [[ -e "$target.part" ]] && part_size="$(stat -c %s "$target.part")"
    if [[ "$part_size" -gt "$size_bytes" ]]; then
      rm -f "$target.part"
      part_size=0
    fi
    if [[ "$part_size" = "$size_bytes" ]]; then
      mv "$target.part" "$target"
    else
      echo "fetch key=$replay_key bytes=$size_bytes resume_from=$part_size"
      fetch "$url" "$target"
    fi
  fi
  actual_size="$(stat -c %s "$target")"
  if [[ "$actual_size" != "$size_bytes" ]]; then
    echo "size mismatch key=$replay_key expected=$size_bytes actual=$actual_size" >&2
    rm -f "$target"; exit 1
  fi
  if [[ "$(head -c 11 "$target" | od -An -tx1 | tr -d ' \n')" != "$SLP_MAGIC" ]]; then
    echo "not a Slippi replay (bad UBJSON header): key=$replay_key" >&2
    rm -f "$target"; exit 1
  fi
  actual_sha="$(sha256sum "$target" | awk '{print $1}')"
  if [[ "$actual_sha" != "$sha256" ]]; then
    echo "SHA-256 mismatch key=$replay_key expected=$sha256 actual=$actual_sha" >&2
    rm -f "$target"; exit 1
  fi
  count=$((count + 1))
  bytes=$((bytes + size_bytes))
  if (( count % 100 == 0 )); then echo "[$(date -Is)] progress files=$count bytes=$bytes"; fi
done < "$RECIPE_DIR/sources.tsv"

[[ "$count" = "$EXPECTED_FILES" ]] || { echo "unexpected file count $count" >&2; exit 1; }
[[ "$bytes" = "$EXPECTED_BYTES" ]] || { echo "unexpected byte total $bytes" >&2; exit 1; }
echo "[$(date -Is)] download done dataset=$DATASET_ID files=$count bytes=$bytes"
