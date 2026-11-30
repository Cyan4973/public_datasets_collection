#!/usr/bin/env bash
# Documentation of how granules.tsv was resolved (2026-11-30). Not part of the
# acquisition path: download.sh uses the pinned granules.tsv only.
#
# 1. List the four UTC days 2024-01-15, 2024-04-15, 2024-07-15, 2024-10-15 of
#    ATMS-SDR in the NOAA NODD bucket (S3 ListObjectsV2, 1000 keys per page,
#    continuation tokens).
# 2. Keep only NOAA-20 operational SDR keys SATMS_j01_*_o??c_ops.h5 (both the
#    oeac and oebc IDPS processing nodes appear; both are the ops product).
# 3. Sort each day's keys and keep sorted index (i * N) // 500 for i = 0..499
#    (N = keys that day): ~500 granules per day, one every ~2.9 min, which
#    walks through every orbit (ascending/descending, all latitudes).
# 4. Record key, size and ETag (single-part uploads: ETag = MD5 of the
#    object, confirmed on two probe granules).
#
# Usage: bash discover.sh > /tmp/granules.tsv
set -euo pipefail
BUCKET="https://noaa-nesdis-n20-pds.s3.amazonaws.com"
DAYS="2024/01/15 2024/04/15 2024/07/15 2024/10/15"
PER_DAY=500
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT
for day in $DAYS; do
  tag="${day//\//}"
  cont=""
  page=0
  while :; do
    url="$BUCKET/?list-type=2&prefix=ATMS-SDR/$day/"
    if [ -n "$cont" ]; then
      enc="$(python3 -c 'import sys,urllib.parse;print(urllib.parse.quote(sys.argv[1],safe=""))' "$cont")"
      url="$url&continuation-token=$enc"
    fi
    curl -fsS --max-time 120 --retry 5 -o "$TMP/$tag.page$page.xml" "$url"
    cont="$(python3 -c 'import re,sys;m=re.search(r"<NextContinuationToken>(.*?)<",open(sys.argv[1]).read());print(m.group(1) if m else "")' "$TMP/$tag.page$page.xml")"
    page=$((page + 1))
    [ -n "$cont" ] || break
  done
done
python3 - "$TMP" "$PER_DAY" <<'PY'
import collections, pathlib, re, sys
tmp, per_day = pathlib.Path(sys.argv[1]), int(sys.argv[2])
pat = re.compile(r"^ATMS-SDR/\d{4}/\d{2}/\d{2}/SATMS_j01_d\d{8}_t\d{7}_e\d{7}_b\d{5}_c\d{20}_o[a-z]{2}c_ops\.h5$")
days = collections.defaultdict(list)
for page in sorted(tmp.glob("*.xml")):
    tag = page.name.split(".")[0]
    for c in re.findall(r"<Contents>(.*?)</Contents>", page.read_text()):
        key = re.search(r"<Key>(.*?)</Key>", c).group(1)
        size = int(re.search(r"<Size>(\d+)</Size>", c).group(1))
        etag = re.search(r"<ETag>&quot;(.*?)&quot;</ETag>", c).group(1)
        if not pat.match(key):
            print(f"skip non-product key {key}", file=sys.stderr)
            continue
        if "-" in etag:
            raise SystemExit(f"multipart ETag on {key}")
        days[tag].append((key, size, etag))
print("# key\tsize_bytes\tmd5_etag")
for tag in sorted(days):
    rows = sorted(days[tag])
    n = len(rows)
    sizes = [r[1] for r in rows]
    print(f"{tag}: {n} keys, {sum(sizes)} bytes, size {min(sizes)}..{max(sizes)}", file=sys.stderr)
    for i in range(per_day):
        key, size, etag = rows[(i * n) // per_day]
        print(f"{key}\t{size}\t{etag}")
PY
