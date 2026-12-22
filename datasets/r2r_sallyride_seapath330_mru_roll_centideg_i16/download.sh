#!/usr/bin/env bash
# Download the 17 pinned R2R 'Kongsberg Seapath 330+ [MRU]' fileset bags of
# R/V Sally Ride (2017-2023) and validate them semantically: exact gz size,
# gzip integrity, bag-info license (Public Domain Mark 1.0), device model,
# R2R format 100185, Payload-Oxum, pinned file list, and per-member size + md5
# from each bag's file-info.txt (pinned in members.tsv).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
DATASET_ID="r2r_sallyride_seapath330_mru_roll_centideg_i16"
case "$DATA_DIR" in /*) ROOT="$DATA_DIR" ;; *) ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DOWNLOAD_DIR="$ROOT/downloads/$DATASET_ID"
LOG_DIR="$ROOT/logs/$DATASET_ID"
UA="openzl-public-datasets-r2r-seapath-download/1.0"
EXPECTED_BAGS=17
EXPECTED_TOTAL=1194857211

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

total=0
count=0
while IFS=$'\t' read -r cruise fileset gz_size _rest; do
  [[ "$cruise" != "cruise_id" ]] || continue
  fileset_url="https://service.rvdata.us/data/cruise/$cruise/fileset/$fileset"
  target="$DOWNLOAD_DIR/${cruise}_${fileset}_ins.tar.gz"
  if [[ -s "$target" && "$(stat -c %s "$target")" = "$gz_size" ]]; then
    echo "cache_hit $cruise fileset=$fileset bytes=$gz_size"
  else
    echo "fetch $cruise fileset=$fileset bytes=$gz_size url=$fileset_url"
    # The R2R fileset URL answers 303 to the R2R Globus HTTPS endpoint; -L follows it.
    curl --globoff --fail --location --silent --show-error \
      -C - --retry 10 --retry-delay 5 --retry-all-errors \
      --speed-limit 1024 --speed-time 120 \
      --user-agent "$UA" --output "$target.part" "$fileset_url"
    actual="$(stat -c %s "$target.part")"
    if [[ "$actual" != "$gz_size" ]]; then
      echo "size mismatch $cruise expected=$gz_size actual=$actual" >&2
      exit 1
    fi
    mv "$target.part" "$target"
  fi
  gzip -t "$target"
  total=$((total + gz_size))
  count=$((count + 1))
done < "$RECIPE_DIR/sources.tsv"

[[ "$count" = "$EXPECTED_BAGS" ]] || { echo "unexpected bag count $count" >&2; exit 1; }
[[ "$total" = "$EXPECTED_TOTAL" ]] || { echo "unexpected total bytes $total" >&2; exit 1; }

# Semantic validation: stream every bag, check bag-info license/device/format,
# file-info vs pinned members.tsv, and size+md5 of every seapath-mru log.
python3 -I "$RECIPE_DIR/scripts/r2r_seapath.py" check \
  --repo-root "$REPO_ROOT" --recipe-dir "$RECIPE_DIR" --data-dir "$DATA_DIR"

sha256sum "$DOWNLOAD_DIR"/*_ins.tar.gz > "$DOWNLOAD_DIR/SHA256SUMS.observed"
cat "$DOWNLOAD_DIR/SHA256SUMS.observed"
echo "[$(date -Is)] download done dataset=$DATASET_ID bags=$count bytes=$total"
