#!/usr/bin/env bash
# Documentation / re-pinning helper (NOT called by download.sh or build.sh).
#
# Lists the IHTest_202009_DistStA/ prefix of the public anonymous AWS Open Data
# bucket s3://ihdataset-01 (us-east-2) with paginated ListObjectsV2 requests,
# keeps every *_NBMWIR*_DistStA.raw object and its .hdr sibling, and writes the
# pinned selection table (key, size, single-part MD5 ETag, band count) to the
# path given as $1 (default: stdout).
#
# Resolution on 2026-12-25: 2,048 keys under IHTest_202009_DistStA/ (3 pages);
# 29 NBMWIR .raw/.hdr pairs (Paths 1-4 and 6; Paths 5, 7, 8 have none).
# The other campaigns (202104, 202108, 202112, 202204) have no NBMWIR product
# (only BBMWIR), so the 2020-09 campaign is the whole NBMWIR population.
# Two pairs of .raw objects carry the same single-part ETag (= MD5 of the
# content) and are byte-identical upstream copies:
#   Path4_Step10 == Path4_Step9, Path4_Step13 == Path4_Step12.
# The copy with the higher Step number is marked keep=0 (duplicate_of=<stem>)
# and is never downloaded; 27 distinct clips remain.
set -euo pipefail

OUT="${1:-/dev/stdout}"
BUCKET="https://ihdataset-01.s3.us-east-2.amazonaws.com"
PREFIX="IHTest_202009_DistStA/"
TMP="$(mktemp -d /tmp/ih_nbmwir_discover.XXXXXX)"
trap 'rm -rf "$TMP"' EXIT

tok=""
i=0
while :; do
  url="$BUCKET/?list-type=2&prefix=$PREFIX"
  if [ -n "$tok" ]; then
    enc="$(python3 -I -c 'import sys,urllib.parse; print(urllib.parse.quote(sys.argv[1], safe=""))' "$tok")"
    url="$url&continuation-token=$enc"
  fi
  page="$TMP/page_$(printf %04d "$i").xml"
  curl -fsS --retry 5 --retry-delay 3 --max-time 120 -o "$page" "$url"
  tok="$(python3 -I -c 'import re,sys; t=open(sys.argv[1]).read(); m=re.search(r"<NextContinuationToken>(.*?)</NextContinuationToken>", t); print(m.group(1) if m else "")' "$page")"
  i=$((i + 1))
  [ -z "$tok" ] && break
done

python3 -I - "$TMP" > "$OUT" <<'PY'
import glob
import html
import re
import sys

rows = {}
n = 0
for f in sorted(glob.glob(sys.argv[1] + "/page_*.xml")):
    t = open(f, encoding="utf-8").read()
    for c in re.findall(r"<Contents>(.*?)</Contents>", t, re.S):
        n += 1
        key = html.unescape(re.search(r"<Key>(.*?)</Key>", c).group(1))
        size = int(re.search(r"<Size>(.*?)</Size>", c).group(1))
        etag = html.unescape(re.search(r"<ETag>(.*?)</ETag>", c).group(1)).strip('"')
        rows[key] = (size, etag)
key_re = re.compile(r"^IHTest_202009_DistStA/Path(\d+)_DistStA/Path\1_Step(\d+)_DistStA/"
                    r"(IHTest_202009_Path\1_Step\2_NBMWIR(_7deg)?_DistStA)\.raw$")
sel = []
for key, (size, etag) in rows.items():
    m = key_re.match(key)
    if not m:
        continue
    hdr = key[:-4] + ".hdr"
    hsize, hetag = rows[hdr]
    if size % 76800:
        raise SystemExit(f"size {size} not a multiple of 320*240: {key}")
    if "-" in etag:
        raise SystemExit(f"multipart ETag (not an MD5) for {key}")
    sel.append([int(m.group(1)), int(m.group(2)), "7deg" if m.group(4) else "none",
                m.group(3), key, size, etag, size // 76800, hdr, hsize, hetag])
sel.sort(key=lambda r: (r[0], r[1]))
first_by_etag = {}
print("path\tstep\tpointing\tstem\traw_key\traw_size\traw_md5_etag\tbands\thdr_key\thdr_size\thdr_md5_etag\tkeep\tduplicate_of")
for r in sel:
    dup = first_by_etag.get(r[6])
    if dup is None:
        first_by_etag[r[6]] = r[3]
    print("\t".join(str(x) for x in r) + f"\t{0 if dup else 1}\t{dup or '-'}")
print(f"listed_keys={n} nbmwir_files={len(sel)} distinct={len(first_by_etag)}", file=sys.stderr)
PY
