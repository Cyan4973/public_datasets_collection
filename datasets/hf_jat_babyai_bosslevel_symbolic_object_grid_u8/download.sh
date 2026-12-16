#!/usr/bin/env bash
# Download the pinned JAT babyai-boss-level train shards 00000-00005 (whole files) plus the
# dataset card (license evidence) from Hugging Face at a pinned commit.
# Every shard is checked against its pinned size and SHA-256 (HF LFS oid), then parsed:
# PAR1 magic, footer, nested schema, row count and discrete_observations value count.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="hf_jat_babyai_bosslevel_symbolic_object_grid_u8"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
REPO="jat-project/jat-dataset"
REV="921defdd6f8ae5271f2d4925150c48dba0cb3199"
FILE_BASE="https://huggingface.co/datasets/$REPO/resolve/$REV"
CARD_URL="https://huggingface.co/datasets/$REPO/raw/$REV/README.md"
RESOURCES_TSV="$RECIPE_DIR/resources.tsv"
UA="openzl-public-datasets-jat-babyai/1.0"

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID rev=$REV"

# ---- dataset card: license + schema evidence ----------------------------------------
CARD="$DOWNLOAD_DIR/README.dataset_card.md"
if [ ! -s "$CARD" ] || [ "${FORCE_DOWNLOAD:-0}" = "1" ]; then
  rm -f "$CARD.part"
  curl --fail --silent --show-error --location --retry 5 --retry-delay 3 --retry-all-errors \
    --max-time 300 --max-filesize 5000000 --user-agent "$UA" --output "$CARD.part" "$CARD_URL"
  mv "$CARD.part" "$CARD"
fi
python3 -I - "$CARD" <<'PY'
import sys
card = open(sys.argv[1], encoding="utf-8").read()
if "license: apache-2.0" not in card or "This dataset is release under the Apache 2.0 license." not in card:
    raise SystemExit("dataset card no longer states the Apache-2.0 license")
for needle in (
    "config_name: babyai-boss-level\n",
    "path: babyai-boss-level/train-*",
    "We used BabyAI's implementation from [Minigrid]",
    "We reused the [bot agent](https://github.com/mila-iqia/babyai)",
    "the concatenation of the symbolic observation flattened and the direction",
):
    if needle not in card:
        raise SystemExit(f"dataset card no longer documents {needle!r}")
print("card_validation=ok license=apache-2.0")
PY

# ---- pinned parquet shards ------------------------------------------------------------
validate() {  # name path size sha
  python3 -I - "$2" "$3" "$4" <<'PY' || return 1
import hashlib, os, sys
path, size, sha = sys.argv[1], int(sys.argv[2]), sys.argv[3]
actual = os.path.getsize(path)
if actual != size:
    raise SystemExit(f"{path}: size {actual} != pinned {size}")
h = hashlib.sha256()
with open(path, "rb") as fh:
    while block := fh.read(16 << 20):
        h.update(block)
if h.hexdigest() != sha:
    raise SystemExit(f"{path}: sha256 {h.hexdigest()} != pinned {sha}")
print(f"checksum=ok {os.path.basename(path)} bytes={size}")
PY
  python3 -I -B "$RECIPE_DIR/scripts/jat_babyai.py" validate-shard "$2" "$1" --resources "$RESOURCES_TSV"
}

total=0
while IFS=$'\t' read -r name url_path size sha rows leaf_values; do
  case "$name" in ''|'#'*) continue ;; esac
  dest="$DOWNLOAD_DIR/$name"
  total=$((total + size))
  if [ -s "$dest" ] && [ "${FORCE_DOWNLOAD:-0}" != "1" ]; then
    if validate "$name" "$dest" "$size" "$sha"; then
      echo "cache_hit $name"
      continue
    fi
    echo "cached $name failed validation; re-downloading"
    rm -f "$dest"
  fi
  [ "${FORCE_DOWNLOAD:-0}" = "1" ] && rm -f "$dest" "$dest.part"
  if [ -f "$dest.part" ] && [ "$(wc -c < "$dest.part")" -ge "$size" ]; then rm -f "$dest.part"; fi
  echo "[$(date -Is)] fetching $url_path ($size bytes, resumable)"
  curl --fail --location --silent --show-error -C - \
    --retry 10 --retry-delay 5 --retry-all-errors \
    --speed-limit 1024 --speed-time 120 \
    --user-agent "$UA" --output "$dest.part" "$FILE_BASE/$url_path"
  if ! validate "$name" "$dest.part" "$size" "$sha"; then
    rm -f "$dest.part"
    echo "ERROR: $name failed validation after download" >&2
    exit 1
  fi
  mv "$dest.part" "$dest"
done < "$RESOURCES_TSV"

echo "[$(date -Is)] download done dataset=$DATASET_ID pinned_bytes=$total (+ dataset card)"
