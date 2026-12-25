#!/usr/bin/env bash
# Documentation of how states.tsv and chunks.tsv were resolved (2026-12-24).
# Not part of the acceptance path; download.sh re-checks everything pinned.
# Writes only to a scratch directory given as $1 (default /tmp/dsgrid_tempo_discover).
#
#  1. ListObjectsV2 of the reference / model-year-2024 prefix (68 objects:
#     CA in 20 parts, the other 48 CONUS states + DC one file each).
#  2. Keep the single-file state partitions, sort by object size, take the 25
#     smallest (DC ND DE WY SD RI WV NH MT ME LA MS NV VT NE AR OK NM ID AL AZ
#     CT SC KS UT; 2.2-41.0 MB files), which bounds the primary output to
#     ~0.76 GB (L1/L2 rows are half of the non-null rows, 8 bytes each).
#  3. For each, a 64 KiB tail range request gives the Parquet footer
#     (length + sha256 + num_rows + value null_count -> states.tsv) and the
#     time_est / end_use / household_and_vehicle_type / county / value
#     column chunk extents (-> chunks.tsv: chunk start = dictionary page
#     offset, length = total_compressed_size). An earlier revision fetched
#     only the time_est dictionary page; the full time_est chunk is now needed
#     to order each segment's values by hour.
set -euo pipefail
OUT="${1:-/tmp/dsgrid_tempo_discover}"
mkdir -p "$OUT/tails"
BUCKET="https://nrel-pds-dsgrid.s3.amazonaws.com"
PREFIX="tempo/tempo-2022/v1.0.0/full_dataset/table.parquet/scenario=reference/tempo_project_model_years=2024/"
curl -fsS --max-time 60 "$BUCKET/?list-type=2&prefix=$PREFIX" -o "$OUT/listing.xml"
python3 -I - "$OUT/listing.xml" > "$OUT/keys.tsv" <<'PY'
import re, sys
x = open(sys.argv[1]).read()
for k, lm, e, s in re.findall(r"<Contents><Key>(.*?)</Key><LastModified>(.*?)</LastModified><ETag>(.*?)</ETag><Size>(\d+)</Size>", x):
    print(re.search(r"state=(\w+)/", k).group(1), k, s, e.replace("&quot;", ""), sep="\t")
PY
awk -F'\t' '{c[$1]++; r[$1]=$0} END{for (s in c) if (c[s]==1) print r[s]}' "$OUT/keys.tsv" \
  | sort -t$'\t' -k3,3n | head -25 > "$OUT/selected.tsv"
while IFS=$'\t' read -r st key size etag; do
  curl -fsS --max-time 60 -r -65536 "$BUCKET/$key" -o "$OUT/tails/$st.bin"
done < "$OUT/selected.tsv"
echo "selected states: $(cut -f1 "$OUT/selected.tsv" | tr '\n' ' ')"
echo "footer tails in $OUT/tails; parse with scripts/tempopq.py (read_footer, column_chunks)"
