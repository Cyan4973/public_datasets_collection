#!/usr/bin/env bash
# Documentation of how sources.tsv was resolved (2026-12-19). Not part of the
# acceptance path: download.sh uses the committed sources.tsv only.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
WORK="${1:-/tmp/autocollect/tfl_santander_cycles_journey_duration_ms_u32/discover}"
mkdir -p "$WORK"

# Anonymous S3 ListObjectsV2 listing of the public bucket behind cycling.data.tfl.gov.uk.
curl -sS --fail --max-time 120 -o "$WORK/list.xml" \
  'https://s3-eu-west-1.amazonaws.com/cycling.data.tfl.gov.uk?list-type=2&prefix=usage-stats/&max-keys=1000'

# Multipart part size used by the publisher (Content-Length of part 1).
curl -sS --fail --max-time 60 -I \
  'https://s3-eu-west-1.amazonaws.com/cycling.data.tfl.gov.uk/usage-stats/379JourneyDataExtract01Sep2023-14Sep2023.csv?partNumber=1' \
  | grep -i -E 'content-length|x-amz-mp-parts-count|etag'

python3 -I "$RECIPE_DIR/scripts/discover.py" "$WORK/list.xml" "$WORK/sources.tsv"
diff "$WORK/sources.tsv" "$RECIPE_DIR/sources.tsv" && echo "sources.tsv unchanged"
