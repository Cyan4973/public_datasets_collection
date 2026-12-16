#!/usr/bin/env bash
# Metadata discovery (not part of the download/build path): resolves months.tsv.
# For every month 2021-01 .. LAST_MONTH it reads the hour-00 file of the 1st:
#   one-byte range GET -> size, ETag, Last-Modified (hour 00; the next non-empty hour
#                         when the hour-00 export has 0 rows: the whole of 2025-03-01 is
#                         empty, so 2025-03 resolves to 2025/3/2/0)
#   tail range GET     -> exact parquet footer (FileMetaData + 8 bytes), its sha256
#   footer statistics  -> target epoch, row groups holding it, byte size of the
#                         epoch/index/balance chunks that download.sh will fetch.
# Transfers only footers (~5-80 KB each). Output: months.tsv in this directory.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SCRATCH="${SCRATCH:-/tmp/autocollect/xatu_beacon_validator_balances_gwei_u64/discover}"
LAST_MONTH="${LAST_MONTH:-2026-12}"
BASE="https://data.ethpandaops.io/xatu/mainnet/databases/default/canonical_beacon_validators"
UA="openzl-public-datasets-xatu-validator-balances/1.0"
mkdir -p "$SCRATCH"
OUT="$RECIPE_DIR/months.tsv"
TMP="$SCRATCH/months.tsv.part"
printf '#month\tpath\tsize\tetag\tlast_modified\tfooter_bytes\tfooter_sha256\tn_row_groups\tfile_rows\ttarget_epoch\trow_groups\tchunk_bytes\n' > "$TMP"

y=2021; m=1
while :; do
  month="$(printf '%04d-%02d' "$y" "$m")"
  [[ "$month" > "$LAST_MONTH" ]] && break
  # hour 00 of the 1st; if that hourly export is empty (0 rows), the next hour, etc.
  # (scans at most 72 hourly exports: days 1-3 of the month)
  found=0
  for slot in $(seq 0 71); do
    day=$((slot / 24 + 1)); hour=$((slot % 24))
    path="$y/$m/$day/$hour"
    url="$BASE/$path.parquet"
    hdr="$SCRATCH/$month.hdr"
    curl -fsS -L --retry 5 --retry-delay 3 --max-time 60 -A "$UA" -r 0-0 -D "$hdr" -o /dev/null "$url"
    size="$(tr -d '\r' < "$hdr" | awk 'tolower($1)=="content-range:" {split($3,a,"/"); print a[2]}' | tail -1)"
    etag="$(tr -d '\r' < "$hdr" | awk 'tolower($1)=="etag:" {print $2}' | tail -1 | tr -d '"')"
    lastmod="$(tr -d '\r' < "$hdr" | awk -F': ' 'tolower($1)=="last-modified" {print $2}' | tail -1)"
    curl -fsS -L --retry 5 --retry-delay 3 --max-time 60 -A "$UA" -r "$((size - 8))-$((size - 1))" -o "$SCRATCH/$month.t8" "$url"
    flen="$(python3 -I -c 'import struct,sys; b=open(sys.argv[1],"rb").read(); assert b[4:]==b"PAR1"; print(struct.unpack("<I",b[:4])[0]+8)' "$SCRATCH/$month.t8")"
    curl -fsS -L --retry 5 --retry-delay 3 --max-time 120 -A "$UA" -r "$((size - flen))-$((size - 1))" -o "$SCRATCH/$month.footer" "$url"
    sha="$(sha256sum "$SCRATCH/$month.footer" | cut -d' ' -f1)"
    plan="$(python3 -I "$RECIPE_DIR/scripts/xatu_balances.py" plan "$SCRATCH/$month.footer" "$size")"
    case "$plan" in *'"empty": true'*) echo "$month $path export is empty; trying the next hour" ;; *) found=1; break ;; esac
  done
  [ "$found" = 1 ] || { echo "ERROR: $month has no non-empty export in days 1-3" >&2; exit 1; }
  line="$(python3 -I -c '
import json, sys
p = json.loads(sys.argv[1])
print("\t".join(map(str, [p["n_row_groups"], p["file_rows"], p["target_epoch"], ",".join(map(str, p["row_groups"])), p["chunk_bytes"]])))
' "$plan")"
  printf '%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\n' "$month" "$path" "$size" "$etag" "$lastmod" "$flen" "$sha" "$line" >> "$TMP"
  echo "$month size=$size footer=$flen $line"
  m=$((m + 1)); if [ "$m" -gt 12 ]; then m=1; y=$((y + 1)); fi
done
mv "$TMP" "$OUT"
awk -F'\t' '!/^#/ {n++; s+=$12; f+=$6} END {printf "months=%d chunk_bytes=%d footer_bytes=%d\n", n, s, f}' "$OUT"
