#!/usr/bin/env bash
# Documentation of how granules.tsv was resolved (2026-11-29). Not part of the
# acquisition path: download.sh uses the pinned granules.tsv only.
#
# 1. List the whole UTC day 2025-06-01 of CrIS-FS-SDR in the NOAA NODD bucket
#    with S3 ListObjectsV2 (1000 keys per page, continuation tokens).
# 2. Sort the 2,700 keys (all SCRIF_j01_*_oeac_ops.h5, one per 32 s granule).
# 3. Keep keys at sorted index 33 + 67*i for i = 0..39 (every 67th granule,
#    ~35.7 min apart; the 101-min orbit makes successive picks walk through
#    ascending/descending passes, day and night, all latitudes).
# 4. Record key, size and ETag (single-part uploads: ETag = MD5 of the
#    object, confirmed on a probe granule).
#
# Usage: bash discover.sh > /tmp/granules.tsv
set -euo pipefail
BUCKET="https://noaa-nesdis-n20-pds.s3.amazonaws.com"
PREFIX="CrIS-FS-SDR/2025/06/01/"
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT
cont=""
page=0
while :; do
  url="$BUCKET/?list-type=2&prefix=$PREFIX"
  if [ -n "$cont" ]; then
    enc="$(python3 -c 'import sys,urllib.parse;print(urllib.parse.quote(sys.argv[1],safe=""))' "$cont")"
    url="$url&continuation-token=$enc"
  fi
  curl -fsS --max-time 120 --retry 5 -o "$TMP/page$page.xml" "$url"
  cont="$(python3 -c 'import re,sys;m=re.search(r"<NextContinuationToken>(.*?)<",open(sys.argv[1]).read());print(m.group(1) if m else "")' "$TMP/page$page.xml")"
  page=$((page + 1))
  [ -n "$cont" ] || break
done
python3 - "$TMP" <<'PY'
import pathlib, re, sys
rows = []
for page in sorted(pathlib.Path(sys.argv[1]).glob("page*.xml")):
    for c in re.findall(r"<Contents>(.*?)</Contents>", page.read_text()):
        key = re.search(r"<Key>(.*?)</Key>", c).group(1)
        size = int(re.search(r"<Size>(\d+)</Size>", c).group(1))
        etag = re.search(r"<ETag>&quot;(.*?)&quot;</ETag>", c).group(1)
        rows.append((key, size, etag))
rows.sort()
if len(rows) != 2700:
    print(f"warning: day listing has {len(rows)} keys (2700 on 2026-11-29)", file=sys.stderr)
print("# key\tsize_bytes\tmd5_etag\tsha256")
for i in range(40):
    key, size, etag = rows[33 + 67 * i]
    print(f"{key}\t{size}\t{etag}\t-")
PY
