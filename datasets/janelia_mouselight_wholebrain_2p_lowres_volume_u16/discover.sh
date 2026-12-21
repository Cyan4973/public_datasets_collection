#!/usr/bin/env bash
# Documentation helper (not part of download/build/verify): re-lists the
# images/<date>/ prefixes of the bucket, records each brain's default.0.tif
# size/ETag, fetches the first 1 MiB of each file and prints a per-brain
# TIFF-layout table. This is how sources.tsv was resolved on 2026-12-20
# (together with a middle-page baseline probe described in README.md).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
DATASET_ID="janelia_mouselight_wholebrain_2p_lowres_volume_u16"
OUT="$REPO_ROOT/$DATA_DIR/discovery/$DATASET_ID"
LOG_DIR="$REPO_ROOT/$DATA_DIR/logs/$DATASET_ID"
BASE="https://janelia-mouselight-imagery.s3.amazonaws.com"

mkdir -p "$OUT" "$LOG_DIR"
exec > >(tee "$LOG_DIR/discover.latest.log") 2>&1

curl -fsS --max-time 120 "$BASE/?list-type=2&delimiter=/&prefix=images/" -o "$OUT/images_prefixes.xml"
grep -o '<Prefix>images/[^<]*/</Prefix>' "$OUT/images_prefixes.xml" \
  | sed -e 's#<Prefix>images/##' -e 's#/</Prefix>##' > "$OUT/dates.txt"
while read -r date; do
  curl -fsS --max-time 120 "$BASE/?list-type=2&delimiter=/&prefix=images/$date/" -o "$OUT/top_$date.xml"
  if grep -q "<Key>images/$date/default.0.tif</Key>" "$OUT/top_$date.xml"; then
    [[ -s "$OUT/head_$date.bin" ]] || curl -fsS --max-time 120 -r 0-1048575 \
      "$BASE/images/$date/default.0.tif" -o "$OUT/head_$date.bin"
  fi
done < "$OUT/dates.txt"

python3 -I "$RECIPE_DIR/scripts/mouselight_tif.py" discover "$OUT" | tee "$OUT/layout_table.tsv"
