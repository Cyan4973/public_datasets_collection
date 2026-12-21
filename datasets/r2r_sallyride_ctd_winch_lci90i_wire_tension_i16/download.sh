#!/usr/bin/env bash
# Download the six pinned R2R CTD-winch fileset bags (R/V Sally Ride CalCOFI
# cruises 2017-2022) and validate them semantically: exact gz size, gzip/tar
# integrity, bag-info license (Public Domain Mark) and device (Markey CAST-6),
# pinned file list, and per-member size + md5 from the bag manifest.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
DATASET_ID="r2r_sallyride_ctd_winch_lci90i_wire_tension_i16"
case "$DATA_DIR" in /*) ROOT="$DATA_DIR" ;; *) ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DOWNLOAD_DIR="$ROOT/downloads/$DATASET_ID"
LOG_DIR="$ROOT/logs/$DATASET_ID"
UA="openzl-public-datasets-r2r-winch-download/1.0"

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

total=0
count=0
while IFS=$'\t' read -r cruise fileset gz_size _oxum _n _model _name _dep _arr _doi fileset_url _bag_url; do
  [[ "$cruise" != "cruise_id" ]] || continue
  target="$DOWNLOAD_DIR/${cruise}_${fileset}_winch.tar.gz"
  if [[ -s "$target" && "$(stat -c %s "$target")" = "$gz_size" ]]; then
    echo "cache_hit $cruise fileset=$fileset bytes=$gz_size"
  else
    echo "fetch $cruise fileset=$fileset bytes=$gz_size url=$fileset_url"
    # The R2R fileset URL answers 303 to the Globus HTTPS endpoint; -L follows it.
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

[[ "$count" = 6 ]] || { echo "unexpected bag count $count" >&2; exit 1; }
[[ "$total" = 1386218876 ]] || { echo "unexpected total bytes $total" >&2; exit 1; }

# Semantic validation: stream every bag, check bag-info license/device,
# file-info vs pinned members.tsv, and size+md5 of every hydro-winch-fwd log.
python3 -I "$RECIPE_DIR/scripts/r2r_winch.py" check \
  --repo-root "$REPO_ROOT" --recipe-dir "$RECIPE_DIR" --data-dir "$DATA_DIR"

sha256sum "$DOWNLOAD_DIR"/*_winch.tar.gz > "$DOWNLOAD_DIR/SHA256SUMS.observed"
cat "$DOWNLOAD_DIR/SHA256SUMS.observed"
echo "[$(date -Is)] download done dataset=$DATASET_ID bags=$count bytes=$total"
