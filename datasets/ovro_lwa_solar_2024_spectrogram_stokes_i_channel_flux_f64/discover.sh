#!/usr/bin/env bash
# Regenerate sources.tsv / excluded_days.tsv (documentation of how resources
# were resolved; not part of the download/build path).
#
# 1. Anonymous S3 ListObjectsV2 of s3://ovro-lwa-solar/spec_fits/2024/
#    (347 keys, not truncated, as of 2026-12-22).
# 2. One 2880-byte range GET per key for the primary FITS header.
# 3. scripts/ovro_spec.py sources keeps files in the 2026-02 reprocessing
#    regime (BITPIX -64, NAXIS 4, NAXIS2 731, NAXIS3 1, NAXIS4 2, pinned
#    FREQMIN/FREQMAX, DATE 2026-02*, 2880-byte header, object size equal to the
#    predicted HDU layout) with NAXIS1 >= 1000, and pins key, Size, ETag,
#    NAXIS1, header SHA-256 and byte offsets of the channel-180 Stokes-I row.
# Total transfer is about 1.1 MB.
set -euo pipefail
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
WORK_DIR="${WORK_DIR:-/tmp/autocollect/ovro_lwa_solar_2024_spectrogram_stokes_i_channel_flux_f64/discover}"
BASE="https://ovro-lwa-solar.s3.us-west-2.amazonaws.com"
mkdir -p "$WORK_DIR/headers"

curl -fsS --retry 5 --max-time 120 -o "$WORK_DIR/listing.xml" \
  "$BASE/?list-type=2&prefix=spec_fits/2024/"

python3 - "$WORK_DIR/listing.xml" > "$WORK_DIR/keys.txt" <<'EOF'
import re, sys
print("\n".join(re.findall(r"<Key>(spec_fits/2024/2024\d{4}\.fits)</Key>", open(sys.argv[1]).read())))
EOF

while read -r key; do
  day="$(basename "$key" .fits)"
  out="$WORK_DIR/headers/$day.hdr"
  [ -s "$out" ] && [ "$(stat -c %s "$out")" -eq 2880 ] && continue
  curl -fsS --retry 5 --max-time 60 -r 0-2879 -o "$out" "$BASE/$key"
done < "$WORK_DIR/keys.txt"

python3 "$RECIPE_DIR/scripts/ovro_spec.py" sources \
  --listing "$WORK_DIR/listing.xml" --headers "$WORK_DIR/headers" \
  --out "$RECIPE_DIR/sources.tsv" --excluded "$RECIPE_DIR/excluded_days.tsv"
