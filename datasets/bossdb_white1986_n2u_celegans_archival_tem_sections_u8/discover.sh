#!/usr/bin/env bash
# Documents how scripts/chunks.tsv was resolved (2026-12-25). Not run by
# download.sh. Lists the whole native-scale prefix white1986/n2u/em/1_1_50/
# with anonymous S3 ListObjectsV2 (continuation-token pagination; 10,570 keys,
# z 1..302, every z holds the complete 7x5 grid of 2048x2048x1 chunks; nothing
# is stored for z = 0). Per-z stored totals are 33-49 MB for z 1..181 and
# about 6.5 MB for z 182..302 (only a small fragment of tissue near the canvas
# centre). 14 sections are taken evenly over the populated range z 1..181 at
# z = 1 + round(i*180/13), i = 0..13, and key / stored size / ETag of their 490
# chunks are printed. Objects are single-part, so the ETag is the MD5 of the
# stored (gzip) bytes.
set -euo pipefail
PREFIX="white1986/n2u/em/1_1_50/"
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT
tok=""
i=0
while :; do
  url="https://bossdb-open-data.s3.amazonaws.com/?list-type=2&prefix=$PREFIX&max-keys=1000"
  if [ -n "$tok" ]; then
    url="$url&continuation-token=$(python3 -I -c 'import sys, urllib.parse; print(urllib.parse.quote(sys.argv[1], safe=""))' "$tok")"
  fi
  curl --fail --silent --show-error --max-time 120 "$url" -o "$TMP/page$(printf %03d $i).xml"
  grep -q '<IsTruncated>true</IsTruncated>' "$TMP/page$(printf %03d $i).xml" || break
  tok="$(grep -o '<NextContinuationToken>[^<]*' "$TMP/page$(printf %03d $i).xml" | sed 's/<NextContinuationToken>//')"
  i=$((i + 1))
done
cat "$TMP"/page*.xml | python3 -I -c '
import collections, re, sys
NX, NY, C = 12830, 8346, 2048
t = sys.stdin.read()
items = re.findall(r"<Key>[^<]*/([0-9_-]+)</Key>.*?<ETag>&quot;([0-9a-f]{32})&quot;</ETag>.*?<Size>(\d+)</Size>", t)
assert len(items) == t.count("<Key>"), "multipart ETag or unparsed key"
rows = collections.defaultdict(dict)
for k, e, s in items:
    (x0, x1), (y0, y1), (z0, z1) = [tuple(map(int, p.split("-"))) for p in k.split("_")]
    assert x0 % C == 0 and x1 == min(x0 + C, NX) and y0 % C == 0 and y1 == min(y0 + C, NY) and z1 == z0 + 1, k
    rows[z0][(x0, y0)] = (k, int(s), e)
grid = [(x, y) for y in range(0, NY, C) for x in range(0, NX, C)]
zs = sorted(rows)
assert all(set(rows[z]) == set(grid) for z in zs), "incomplete section"
tot = {z: sum(v[1] for v in rows[z].values()) for z in zs}
populated = [z for z in zs if tot[z] > 20_000_000]
assert populated == list(range(1, 182)), (populated[0], populated[-1], len(populated))
sel = [1 + round(i * 180 / 13) for i in range(14)]
print("key\tsize_bytes\tmd5")
n = s_all = 0
for z in sel:
    for (x, y) in grid:
        k, s, e = rows[z][(x, y)]
        print(k, s, e, sep="\t")
        n += 1
        s_all += s
print(f"# {len(items)} keys, z {zs[0]}..{zs[-1]}, populated z 1..181; selected z = {sel}; {n} chunks, {s_all} stored bytes", file=sys.stderr)
'
