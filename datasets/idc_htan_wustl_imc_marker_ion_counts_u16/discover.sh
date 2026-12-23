#!/usr/bin/env bash
# Authoring-time discovery (run once on 2026-12-22; result pinned in
# instances.tsv). Not part of download/build/verify.
#
# 1. IDC v3 POST /sql: every instance of the 78 HTAN-WUSTL IMC series
#    (2,147 instances; result is far below the 5,000-row cap, truncated=false).
# 2. 12 KiB header range GET of each of the 1,482 instances without a coded
#    staining substance, to read OpticalPathDescription.
# 3. Keep the single 'Histone H3' channel instance of each series (78), HEAD
#    each object for its size and S3 ETag (single-part MD5), and write
#    instances.tsv.new for review.
#
# Usage: bash discover.sh [scratch_dir]   (default /tmp/autocollect/<id>/discover)
set -euo pipefail
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATASET_ID="idc_htan_wustl_imc_marker_ion_counts_u16"
OUT="${1:-/tmp/autocollect/$DATASET_ID/discover}"
BUCKET_URL="https://idc-open-data.s3.amazonaws.com"
IDC_API="https://api.imaging.datacommons.cancer.gov/v3"
PY="python3 -I $RECIPE_DIR/scripts/discover.py"
mkdir -p "$OUT/hdr"

$PY sql-query > "$OUT/query.json"
curl -fsS --max-time 300 -X POST -H 'Content-Type: application/json' --data @"$OUT/query.json" \
  -o "$OUT/all.json" "$IDC_API/sql"

$PY uncoded "$OUT/all.json" > "$OUT/uncoded.txt"
export OUT BUCKET_URL
xargs -P 12 -I{} sh -c 'f="$OUT/hdr/$(basename {}).hdr"; [ -s "$f" ] || curl -fsS --max-time 60 -r 0-12287 -o "$f" "$BUCKET_URL/{}.dcm"' \
  < "$OUT/uncoded.txt"

$PY pick "$OUT/all.json" "$OUT/hdr" > "$OUT/picked.txt"
: > "$OUT/heads.txt"
while read -r obj; do
  curl -fsSI --max-time 60 "$BUCKET_URL/$obj.dcm" | tr -d '\r' \
    | awk -v o="$obj" '/^[Ee][Tt]ag:|^[Cc]ontent-[Ll]ength:/{printf "%s ", $0} END{print o}' >> "$OUT/heads.txt"
done < "$OUT/picked.txt"
$PY tsv "$OUT/all.json" "$OUT/hdr" "$OUT/heads.txt" > "$RECIPE_DIR/instances.tsv.new"
echo "wrote $RECIPE_DIR/instances.tsv.new"
