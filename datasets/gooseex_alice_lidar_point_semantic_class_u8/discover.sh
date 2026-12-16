#!/usr/bin/env bash
# Documents how sources.tsv was resolved. Not part of the acceptance path.
#
# Fetches only the two archive tails (train 1,454,951 bytes incl. ZIP64 end
# records; val 143,302 bytes), re-derives the selection (every 4th annotated
# sweep in frame order of each ALICE sequence) and diffs it against the pinned
# sources.tsv. Each tail is a bounded exact range (no -C -: curl 7.76 lets it
# override --range).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="gooseex_alice_lidar_point_semantic_class_u8"
OUT_DIR="$DATA_ROOT/discovery/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$OUT_DIR" "$LOG_DIR"
exec > >(tee "$LOG_DIR/discover.latest.log") 2>&1

curl --fail --silent --show-error --location --retry 5 --speed-limit 1024 --speed-time 120 \
  --range 9488875664-9490330614 --max-filesize 1500000 --dump-header "$OUT_DIR/train_tail.headers" \
  --output "$OUT_DIR/train_tail.bin" "https://goose-dataset.de/storage/gooseEx_3d_train.zip"
curl --fail --silent --show-error --location --retry 5 --speed-limit 1024 --speed-time 120 \
  --range 853106477-853249778 --max-filesize 150000 --dump-header "$OUT_DIR/val_tail.headers" \
  --output "$OUT_DIR/val_tail.bin" "https://goose-dataset.de/storage/gooseEx_3d_val.zip"
python3 -I "$RECIPE_DIR/scripts/gooseex_zip.py" select --tail-dir "$OUT_DIR" --out "$OUT_DIR/sources.tsv"
diff -u "$RECIPE_DIR/sources.tsv" "$OUT_DIR/sources.tsv" && echo "selection matches pinned sources.tsv"
