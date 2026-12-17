#!/usr/bin/env bash
# Download the N-MNIST Test split (10,000 ATIS saccade recordings, 210,180,335 B)
# plus the shipped licence/readme files from the Hugging Face mirror
# Blackrose900/N-MNIST at a pinned revision.
#
# The file inventory (path, size, LFS sha256) is pinned in files.tsv
# (re-derivable with discover.sh). Files are fetched with curl --parallel
# (at most 4 concurrent transfers, retries with exponential backoff that honour
# Retry-After on HTTP 429), into *.part files that are only promoted after the
# size and sha256 match. Re-runs skip files already present with the right size.
# A final pass re-checks every file's sha256 and event structure
# (len % 5 == 0, X/Y address <= 34) and deletes anything invalid.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="hf_nmnist_atis_saccade_event_x_address_u8"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
HELPER="$RECIPE_DIR/scripts/nmnist.py"
UA="openzl-public-datasets-nmnist/1.0"
export PYTHONDONTWRITEBYTECODE=1

REV="e3258ce36600068ff896b6df5a177d20d38d5163"
BASE="https://huggingface.co/datasets/Blackrose900/N-MNIST/resolve/$REV"
CHUNK=500
MAX_PASSES=12

mkdir -p "$DOWNLOAD_DIR/meta" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID revision=$REV"

size_of() { stat -L -c %s "$1"; }

# 1. Small metadata files shipped with the data (licence evidence, format spec).
#    local name | url path | bytes | sha256
META=(
  "LICENSE.txt|LICENSE.txt|238|18ff0ec65fcf0eada059ff8f88067a6e9b63b2ff01aaf1f3a149e09afa453b4c"
  "ReadMe_MNIST.txt|ReadMe%28MNIST%29.txt|1580|9486abd2e29f92b62e0d3d854da8ef668be1437f577ef82bb99051483eefbdf0"
  "ReadMe.txt|ReadMe.txt|236|18d10d1d30df3a70274ab730718bbf107e90fa2ef9114db3cfe447c4e55f51b2"
  "README.md|README.md|30|8f0c7e5b67cd5f155f6570a713fd5f75ed8202614734e37df3566efa045460d2"
)
for entry in "${META[@]}"; do
  IFS='|' read -r name path bytes sha <<<"$entry"
  dst="$DOWNLOAD_DIR/meta/$name"
  if [ -f "$dst" ] && [ "$(size_of "$dst")" = "$bytes" ] && [ "$(sha256sum "$dst" | awk '{print $1}')" = "$sha" ]; then
    echo "cache_hit meta/$name"
    continue
  fi
  rm -f "$dst" "$dst.part"
  curl --fail --silent --show-error --location --retry 8 --retry-all-errors --max-time 120 \
    --max-filesize 100000 --user-agent "$UA" --output "$dst.part" "$BASE/$path"
  if [ "$(size_of "$dst.part")" != "$bytes" ] || [ "$(sha256sum "$dst.part" | awk '{print $1}')" != "$sha" ]; then
    echo "FATAL: meta/$name does not match its pin (size $(size_of "$dst.part"))" >&2
    rm -f "$dst.part"
    exit 1
  fi
  mv "$dst.part" "$dst"
  echo "fetched meta/$name"
done
grep -q "Creative Commons Attribution-ShareAlike 4.0" "$DOWNLOAD_DIR/meta/LICENSE.txt" \
  || { echo "FATAL: LICENSE.txt no longer states CC BY-SA 4.0" >&2; exit 1; }
grep -q "bit 39 - 32: Xaddress" "$DOWNLOAD_DIR/meta/ReadMe_MNIST.txt" \
  || { echo "FATAL: ReadMe(MNIST).txt no longer documents the 40-bit event layout" >&2; exit 1; }

# 2. The 10,000 Test recordings.
CFG_DIR="$DOWNLOAD_DIR/.curlcfg"
mkdir -p "$CFG_DIR"
for d in 0 1 2 3 4 5 6 7 8 9; do mkdir -p "$DOWNLOAD_DIR/Test/$d"; done
pass=0
while :; do
  pass=$((pass + 1))
  missing="$(python3 -I "$HELPER" plan --recipe-dir "$RECIPE_DIR" --download-dir "$DOWNLOAD_DIR" \
    --config "$CFG_DIR/all.cfg")"
  echo "[$(date -Is)] pass=$pass missing=$missing"
  [ "$missing" = "0" ] && break
  if [ "$pass" -gt "$MAX_PASSES" ]; then
    echo "FATAL: $missing files still missing after $MAX_PASSES passes; re-run download.sh to resume" >&2
    exit 1
  fi
  [ "$pass" -gt 1 ] && sleep $((pass * 15))
  rm -f "$CFG_DIR"/chunk_*
  # two config lines (url, output) per file
  split -l $((2 * CHUNK)) -d -a 3 "$CFG_DIR/all.cfg" "$CFG_DIR/chunk_"
  for cfg in "$CFG_DIR"/chunk_*; do
    curl --parallel --parallel-max 4 --fail --silent --show-error --location \
      --retry 10 --retry-max-time 900 --retry-all-errors \
      --connect-timeout 30 --max-time 300 --speed-limit 512 --speed-time 60 \
      --max-filesize 100000 --user-agent "$UA" --config "$cfg" \
      || echo "curl reported failures in $(basename "$cfg") (will retry in next pass)"
    done_n="$(find "$DOWNLOAD_DIR/Test" -type f \( -name '*.bin' -o -name '*.bin.part' \) | wc -l)"
    echo "[$(date -Is)] chunk $(basename "$cfg") done; files_on_disk=$done_n"
  done
done
rm -rf "$CFG_DIR"

# 3. Full validation: sizes, sha256, event structure.
python3 -I "$HELPER" check --recipe-dir "$RECIPE_DIR" --download-dir "$DOWNLOAD_DIR"
echo "[$(date -Is)] download done dataset=$DATASET_ID"
