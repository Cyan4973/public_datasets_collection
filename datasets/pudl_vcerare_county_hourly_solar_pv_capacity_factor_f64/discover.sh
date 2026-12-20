#!/usr/bin/env bash
# Maintenance helper (not part of download/build/verify): resolve the pinned
# resources.tsv row for the PUDL out_vcerare__hourly_available_capacity_factor
# Parquet file of one versioned PUDL release. HEAD for size + ETag, 8-byte tail
# range for the footer length, then the footer range (~3.2 MB); scripts/vce.py
# describe validates the schema, selects the row groups whose report_year
# statistics cover 2023 and prints key, size, ETag, footer length, footer
# SHA-256, row count, row-group count, report year, selected row-group count and
# the byte total of the six needed column chunks of those row groups.
# Resolved 2026-12-20 for v2026.12.0 (pudl 2026.11.1.dev38, created 2026-12-09).
# Usage: bash discover.sh > resources.tsv.new   (review, then replace resources.tsv)
set -euo pipefail
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
BASE="https://s3.us-west-2.amazonaws.com/pudl.catalyst.coop"
RELEASE="${RELEASE:-v2026.12.0}"
TMP="$(mktemp -d /tmp/vcerare_discover.XXXXXX)"
trap 'rm -rf "$TMP"' EXIT
key="$RELEASE/out_vcerare__hourly_available_capacity_factor.parquet"
url="$BASE/$key"
hdr="$(curl -fsSI --max-time 60 "$url" | tr -d '\r')"
size="$(awk 'tolower($1)=="content-length:"{print $2}' <<< "$hdr" | tail -n1)"
etag="$(awk 'tolower($1)=="etag:"{print $2}' <<< "$hdr" | tail -n1 | tr -d '"')"
curl -fsS --max-time 60 --range "$((size - 8))-$((size - 1))" -o "$TMP/last8" "$url"
flen="$(python3 -I -c 'import struct,sys; b=open(sys.argv[1],"rb").read(); assert b[4:]==b"PAR1"; print(struct.unpack("<I",b[:4])[0])' "$TMP/last8")"
curl -fsS --max-time 300 --range "$((size - flen - 8))-$((size - 1))" -o "$TMP/footer" "$url"
echo -e "# key\tsize\tetag\tfooter_len\tfooter_sha256\tnum_rows\tnum_row_groups\treport_year\tselected_row_groups\tneeded_chunk_bytes"
python3 -I -B "$RECIPE_DIR/scripts/vce.py" describe "$key" "$size" "$etag" "$TMP/footer"
