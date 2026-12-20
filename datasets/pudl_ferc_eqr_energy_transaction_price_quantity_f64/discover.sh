#!/usr/bin/env bash
# Maintenance helper (not part of download/build/verify): resolve the pinned
# resources.tsv rows for the PUDL FERC EQR transaction quarters listed below.
# Per quarter: HEAD for size + ETag, 8-byte tail range for the footer length,
# then the footer range; scripts/eqr.py describe validates the schema and
# prints quarter, key, size, ETag, footer length, footer SHA-256, row count,
# row-group count and the byte total of the five needed column chunks.
# Usage: bash discover.sh > resources.tsv.new   (review, then replace resources.tsv)
set -euo pipefail
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
BASE="https://s3.us-west-2.amazonaws.com/pudl.catalyst.coop"
QUARTERS="${QUARTERS:-2013q3 2013q4}"
TMP="$(mktemp -d /tmp/eqr_discover.XXXXXX)"
trap 'rm -rf "$TMP"' EXIT
echo -e "# quarter\tkey\tsize\tetag\tfooter_len\tfooter_sha256\tnum_rows\tnum_row_groups\tneeded_chunk_bytes"
for q in $QUARTERS; do
  key="ferceqr/core_ferceqr__transactions/$q.parquet"
  url="$BASE/$key"
  hdr="$(curl -fsSI --max-time 60 "$url" | tr -d '\r')"
  size="$(awk 'tolower($1)=="content-length:"{print $2}' <<< "$hdr" | tail -n1)"
  etag="$(awk 'tolower($1)=="etag:"{print $2}' <<< "$hdr" | tail -n1 | tr -d '"')"
  curl -fsS --max-time 60 --range "$((size - 8))-$((size - 1))" -o "$TMP/$q.last8" "$url"
  flen="$(python3 -I -c 'import struct,sys; b=open(sys.argv[1],"rb").read(); assert b[4:]==b"PAR1"; print(struct.unpack("<I",b[:4])[0])' "$TMP/$q.last8")"
  curl -fsS --max-time 300 --range "$((size - flen - 8))-$((size - 1))" -o "$TMP/$q.footer" "$url"
  python3 -I -B "$RECIPE_DIR/scripts/eqr.py" describe "$q" "$key" "$size" "$etag" "$TMP/$q.footer"
done
