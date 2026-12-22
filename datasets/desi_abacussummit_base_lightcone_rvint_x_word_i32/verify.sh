#!/usr/bin/env bash
# Independently re-derive and check the LightCone0 rvint x-word samples against
# the downloaded ASDF files, the pinned checksums, the index and the manifest.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="desi_abacussummit_base_lightcone_rvint_x_word_i32"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/verify.$RUN_TS.log" "$LOG_DIR/verify.latest.log") 2>&1
echo "[$(date -Is)] verify start dataset=$DATASET_ID"

# Whole-file integrity against the publisher's lightcones/rv/checksums.crc32
# (POSIX cksum CRC + byte length), pinned in sources.tsv.
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
nfiles=0
while IFS=$'\t' read -r -u 3 box url file_bytes last_modified crc rest; do
  [ "$box" = "box" ] && continue
  f="$DOWNLOAD_DIR/${box}_LightCone0_rv_Step1090.asdf"
  got="$(cksum "$f" | awk '{print $1" "$2}')"
  if [ "$got" != "$crc $file_bytes" ]; then
    echo "FATAL: $box cksum '$got' != publisher '$crc $file_bytes'" >&2
    exit 1
  fi
  nfiles=$((nfiles + 1))
done 3< "$RECIPE_DIR/sources.tsv"
[ "$nfiles" = 25 ] || { echo "FATAL: checked $nfiles files, expected 25" >&2; exit 1; }
echo "publisher_cksum_ok files=$nfiles"

python3 -I -B "$RECIPE_DIR/scripts/verify_samples.py" --data-root "$DATA_ROOT" \
  --pins "$RECIPE_DIR/sources.tsv" --manifest "$RECIPE_DIR/manifest.toml"

echo "[$(date -Is)] verify done dataset=$DATASET_ID"
