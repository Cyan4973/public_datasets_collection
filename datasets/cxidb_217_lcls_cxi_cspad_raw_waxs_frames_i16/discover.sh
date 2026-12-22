#!/usr/bin/env bash
# Documents how scripts/pins.tsv was resolved (run once at authoring time; not
# part of the download/build path). Metadata only: one directory listing and
# one HEAD request per pure-water file.
#
#   1. Fetch https://cxidb.org/data/217/X-ray_diffraction_data/ and keep every
#      R0xxStageN.h5 with 61 <= xx <= 92 (README.TXT: R061-R092 are pure-water
#      drops; R154-R164 AgI-doped and R177-R184 dust-doped are excluded; no
#      M025-M033 files are published in this directory).
#   2. HEAD each kept file and record Content-Length / Last-Modified / ETag.
#   3. scripts/select_pins.py applies the selection rule and writes pins.tsv.
#
# Usage: bash discover.sh [OUT_DIR]   (default /tmp/autocollect/<id>/discover)
set -euo pipefail
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ID="cxidb_217_lcls_cxi_cspad_raw_waxs_frames_i16"
OUT="${1:-/tmp/autocollect/$ID/discover}"
BASE="https://cxidb.org/data/217/X-ray_diffraction_data"
UA="openzl-public-datasets-acquisition/1.0"
mkdir -p "$OUT"
curl -fsS --max-time 120 --user-agent "$UA" -o "$OUT/listing.html" "$BASE/"
python3 -I "$RECIPE_DIR/scripts/cspad217.py" list-pure-water "$OUT/listing.html" > "$OUT/pure_water.txt"
: > "$OUT/heads.tsv"
while read -r name; do
  hdr="$(curl -fsSI --max-time 60 --retry 5 --retry-delay 5 --user-agent "$UA" "$BASE/$name")"
  len="$(printf '%s\n' "$hdr" | tr -d '\r' | awk -F': ' 'tolower($1)=="content-length"{v=$2} END{print v}')"
  lm="$(printf '%s\n' "$hdr" | tr -d '\r' | awk -F': ' 'tolower($1)=="last-modified"{v=$2} END{print v}')"
  et="$(printf '%s\n' "$hdr" | tr -d '\r' | awk -F': ' 'tolower($1)=="etag"{v=$2} END{print v}')"
  printf '%s\t%s\t%s\t%s\n' "$name" "$len" "$lm" "$et" >> "$OUT/heads.tsv"
done < "$OUT/pure_water.txt"
python3 -I "$RECIPE_DIR/scripts/select_pins.py" "$OUT/heads.tsv" > "$OUT/pins.tsv"
echo "wrote $OUT/pins.tsv ($(grep -vc '^#' "$OUT/pins.tsv") files); copy to $RECIPE_DIR/scripts/pins.tsv after review"
