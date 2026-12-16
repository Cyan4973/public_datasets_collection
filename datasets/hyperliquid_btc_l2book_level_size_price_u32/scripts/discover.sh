#!/usr/bin/env bash
# Resolve the pinned object list (resources.tsv) for hyperliquid_btc_l2book_level_size_price_u32.
# Metadata-only: one anonymous HEAD per candidate object (x-amz-checksum-mode: ENABLED returns
# the S3 FULL_OBJECT SHA-256). Run once by the author on 2026-12-16; download.sh never calls it.
#
# Selection rule (deterministic):
#   window   = 2025-01-01 .. 2026-05-31 UTC (516 days; steady ~0.55 s l2Book cadence, see README)
#   samples  = 120; sample i (0..119) targets day  start + floor(i * 516 / 120)
#              and hour (7 * i) mod 24  (7 is coprime with 24: every hour of day used 5 times)
#   fallback = if BTC.lz4 is missing (HTTP 404) or smaller than 250,000 bytes at that hour
#              (truncated hour / post-2026-06 low-cadence regime), try hour+1, hour+2, ... (mod 24)
#              on the same day, then the same hour sequence on the following days (up to +7 days,
#              never past the window end, never re-pinning an object already chosen). Whole days
#              are missing upstream in 2025-10 (16 partial, 20-22) and 2025-11 (19-22).
#   Quiet hours legitimately compress to 0.4-0.6 MB (probed: 6,242-6,367 snapshots), so the size
#   prefilter is deliberately low; snapshot count and cadence are validated on content by
#   download.sh (scripts/l2book.py check).
set -euo pipefail
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
OUT="${1:-$RECIPE_DIR/resources.tsv}"
BUCKET="https://aws-public-blockchain.s3.us-east-2.amazonaws.com"
PREFIX="v1.1/hyperliquid/mainnet/market_data"
MIN_SIZE=250000

tmp="$(mktemp)"
printf '#sample_id\tdate\thour\tkey\tsize\tetag\tsha256\tlast_modified\n' > "$tmp"
python3 -I - <<'PY' > "$tmp.cand"
import datetime
start = datetime.date(2025, 1, 1)
end = datetime.date(2026, 5, 31)
days = (end - start).days + 1
assert days == 516
for i in range(120):
    d0 = start + datetime.timedelta(days=(i * days) // 120)
    h0 = (7 * i) % 24
    for dd in range(8):
        d = d0 + datetime.timedelta(days=dd)
        if d > end:
            break
        for k in range(24):
            print(i, d.strftime("%Y%m%d"), (h0 + k) % 24)
PY
done_i=-1
while read -r i date hour; do
  [ "$i" -le "$done_i" ] && continue
  if [ "$i" -gt $((done_i + 1)) ]; then echo "ERROR: no usable hour for sample $((done_i + 1))" >&2; exit 1; fi
  key="$PREFIX/$date/$hour/l2Book/BTC.lz4"
  if grep -q "	$key	" "$tmp"; then echo "skip $key already pinned" >&2; continue; fi
  hdr="$(curl -sS -I --max-time 30 --retry 3 -H 'x-amz-checksum-mode: ENABLED' "$BUCKET/$key" | tr -d '\r')" || true
  code="$(printf '%s\n' "$hdr" | awk '/^HTTP\/[0-9.]+ [0-9]+/{c=$2} END{print c}')"
  [ "$code" = "200" ] || { echo "skip $key http=$code" >&2; continue; }
  size="$(printf '%s\n' "$hdr" | awk 'tolower($1)=="content-length:"{print $2}' | tail -n1)"
  etag="$(printf '%s\n' "$hdr" | awk 'tolower($1)=="etag:"{print $2}' | tail -n1 | tr -d '"')"
  b64="$(printf '%s\n' "$hdr" | awk 'tolower($1)=="x-amz-checksum-sha256:"{print $2}' | tail -n1)"
  lm="$(printf '%s\n' "$hdr" | awk -F': ' 'tolower($1)=="last-modified"{print $2}' | tail -n1)"
  if [ "${size:-0}" -lt "$MIN_SIZE" ]; then echo "skip $key size=$size" >&2; continue; fi
  sha="$(printf '%s' "$b64" | base64 -d | od -An -tx1 | tr -d ' \n')"
  [ "${#sha}" = 64 ] || { echo "ERROR: no sha256 for $key" >&2; exit 1; }
  printf '%s_h%02d\t%s\t%s\t%s\t%s\t%s\t%s\t%s\n' "$date" "$hour" "$date" "$hour" "$key" "$size" "$etag" "$sha" "$lm" >> "$tmp"
  done_i=$i
done < "$tmp.cand"
rm -f "$tmp.cand"
[ "$done_i" = 119 ] || { echo "ERROR: resolved only $((done_i + 1)) samples" >&2; exit 1; }
mv "$tmp" "$OUT"
echo "wrote $OUT rows=$(grep -vc '^#' "$OUT")"
