#!/usr/bin/env bash
# Documentation of how sources.tsv was resolved (not part of the
# download/build path; run manually, small metadata requests only).
#
# 1. hrsl_general-latest.vrt lists 237 SourceFilename entries: 156 v1.5/*
#    (used) and 81 v1/* v1.1 tiles (excluded: older generation).
# 2. The S3 ListObjectsV2 listing of hrsl-cogs/hrsl_general/v1.5/ gives size,
#    ETag and Last-Modified for those 156 files (502 v1.5 tifs exist in total;
#    older sub-versions not named in the VRT are ignored).
# 3. For candidate files, scripts/probe_tiles.py range-reads IFD0 (first
#    384 KiB) and 60 random non-empty full-resolution tiles to estimate the
#    number of positive cells, distinct values and the top-value share.
#    Its output columns ifd0_* and probe_est_output_mb are copied into sources.tsv.
set -euo pipefail
OUT="${1:-/tmp/autocollect/dataforgood_hrsl_v15_population_density_f64/discover}"
mkdir -p "$OUT"
BASE="https://dataforgood-fb-data.s3.amazonaws.com"
curl -fsS --max-time 120 -o "$OUT/latest.vrt" "$BASE/hrsl-cogs/hrsl_general/hrsl_general-latest.vrt"
grep -o '<SourceFilename[^<]*</SourceFilename>' "$OUT/latest.vrt" | sed 's/<[^>]*>//g' | sort -u > "$OUT/vrt_sources.txt"
echo "VRT sources: $(wc -l < "$OUT/vrt_sources.txt") (v1.5: $(grep -c '^v1.5/' "$OUT/vrt_sources.txt"))"
curl -fsS --max-time 120 -o "$OUT/list1.xml" "$BASE/?list-type=2&prefix=hrsl-cogs/hrsl_general/v1.5/&max-keys=1000"
tok="$(grep -o '<NextContinuationToken>[^<]*' "$OUT/list1.xml" | sed 's/<NextContinuationToken>//' || true)"
if [[ -n "$tok" ]]; then
  curl -fsS --max-time 120 -G -o "$OUT/list2.xml" "$BASE/" --data-urlencode "list-type=2" \
    --data-urlencode "prefix=hrsl-cogs/hrsl_general/v1.5/" --data-urlencode "continuation-token=$tok"
fi
echo "listing saved under $OUT; probe candidates with: python3 -I scripts/probe_tiles.py v1.5/<file>.tif ..."
