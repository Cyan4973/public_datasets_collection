#!/usr/bin/env bash
# Re-pin resources.tsv (documentation of how the pins were resolved; not part
# of the download/build path). For each month it fetches only the last 256 KiB
# of the TLC monthly Parquet file (one HTTP range request), then prints the
# resources.tsv row: size + ETag from the range response, footer length and
# SHA-256, row count, row groups, and the summed compressed sizes of the
# fare_amount / trip_distance column chunks.
#
# Usage: bash discover.sh > /tmp/resources.tsv   (writes scratch under /tmp)
set -euo pipefail
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
TMP="$(mktemp -d /tmp/nyc_tlc_discover.XXXXXX)"
trap 'rm -rf "$TMP"' EXIT
printf '# month\tsize\tetag\tfooter_len\tfooter_sha256\tnum_rows\tnum_row_groups\tfare_chunk_bytes\tdistance_chunk_bytes\n'
for month in 2023-07 2023-08 2023-09 2023-10 2023-11 2023-12 \
             2024-01 2024-02 2024-03 2024-04 2024-05 2024-06 \
             2024-07 2024-08 2024-09 2024-10 2024-11 2024-12; do
  url="https://d37ci6vzurychx.cloudfront.net/trip-data/yellow_tripdata_$month.parquet"
  curl --fail --silent --show-error --max-time 120 --range -262144 \
    --dump-header "$TMP/hdr" --output "$TMP/tail" "$url"
  python3 -I -B "$RECIPE_DIR/scripts/tlc.py" pin "$TMP/tail" "$TMP/hdr" "$month"
done
