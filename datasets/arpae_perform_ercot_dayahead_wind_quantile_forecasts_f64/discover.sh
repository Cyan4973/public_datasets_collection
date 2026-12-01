#!/usr/bin/env bash
# Documents how sites.tsv was resolved. Not part of the acquisition path.
# Usage: bash discover.sh [saved_listing.xml] > sites.tsv
# Lists the ERCOT 2018 day-ahead site-level wind forecast prefix of the public
# arpa-e-perform bucket (one ListObjectsV2 page; 264 keys, not truncated on
# 2026-11-30), sorts the keys by code point, and keeps every 5th key starting
# at index 0 (53 sites). Size and ETag (single-part, so the MD5 of the object)
# are pinned per key.
set -euo pipefail
PREFIX="ERCOT/2018/Wind/Forecasts/Day-ahead/Site_level/"
LISTING="${1:-}"
if [ -z "$LISTING" ]; then
  LISTING="$(mktemp)"
  trap 'rm -f "$LISTING"' EXIT
  curl -fsS --max-time 120 -o "$LISTING" \
    "https://arpa-e-perform.s3.amazonaws.com/?list-type=2&prefix=$PREFIX"
fi
python3 -I - "$LISTING" "$PREFIX" <<'PY'
import re
import sys

text = open(sys.argv[1], encoding="utf-8").read()
prefix = sys.argv[2]
if "<IsTruncated>false</IsTruncated>" not in text:
    raise SystemExit("listing is truncated; paginate before selecting")
items = re.findall(r"<Key>(.*?)</Key>.*?<ETag>(.*?)</ETag><Size>(\d+)</Size>", text, flags=re.S)
pattern = re.compile(re.escape(prefix) + r"Site_[A-Za-z0-9_.\-]+_wind_day-ahead_fcst_2018\.h5")
rows = []
for key, etag, size in items:
    if not pattern.fullmatch(key):
        raise SystemExit(f"unexpected key {key}")
    md5 = etag.replace("&quot;", "").strip('"')
    if not re.fullmatch(r"[0-9a-f]{32}", md5):
        raise SystemExit(f"multipart or odd ETag for {key}: {etag}")
    rows.append((key, int(size), md5))
rows.sort(key=lambda row: row[0])
if len(rows) != 264:
    raise SystemExit(f"expected 264 keys, got {len(rows)}")
print("index\tkey\tsize_bytes\tmd5")
for index, (key, size, md5) in enumerate(rows):
    if index % 5 == 0:
        print(f"{index}\t{key}\t{size}\t{md5}")
PY
