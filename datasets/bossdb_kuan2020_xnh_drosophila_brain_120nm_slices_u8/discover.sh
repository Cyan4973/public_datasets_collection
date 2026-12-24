#!/usr/bin/env bash
# Documents how scripts/chunks.tsv was resolved (2026-12-24). Not run by
# download.sh. Lists the whole mip-0 prefix of drBrain_120nm_rec with anonymous
# S3 ListObjects (v1, marker pagination; 8,575 keys = 175 z chunk rows x 49,
# z 0..2800), checks every listed row is complete, skips the outermost 8 rows at
# each end of the populated depth (z < 128 and z >= 2672, the top/bottom of the
# brain), picks 20 rows evenly spread over the remaining rows 8..166 (row index
# 8 + round(i*158/19), i = 0..19), and prints
# key / stored size / ETag for their 980 chunks. For these single-part objects
# the ETag is the MD5 of the stored gzip bytes.
set -euo pipefail
PREFIX="kuan_phelps2020/drosophila_brain_120nm/drBrain_120nm_rec/120.0_120.0_120.0/"
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT
marker=""
i=0
while :; do
  curl --fail --silent --show-error --max-time 120 \
    "https://bossdb-open-data.s3.amazonaws.com/?prefix=$PREFIX&max-keys=1000&marker=$marker" -o "$TMP/page$i.xml"
  grep -q '<IsTruncated>true</IsTruncated>' "$TMP/page$i.xml" || break
  last="$(grep -o '<Key>[^<]*</Key>' "$TMP/page$i.xml" | tail -1 | sed 's/<[^>]*>//g')"
  marker="$(python3 -I -c 'import sys, urllib.parse; print(urllib.parse.quote(sys.argv[1], safe=""))' "$last")"
  i=$((i + 1))
done
cat "$TMP"/page*.xml | python3 -I -c '
import collections, re, sys
t = sys.stdin.read()
items = re.findall(r"<Key>[^<]*/([0-9_-]+)</Key>.*?<ETag>&quot;([0-9a-f]{32})&quot;</ETag>.*?<Size>(\d+)</Size>", t)
rows = collections.defaultdict(dict)
for k, e, s in items:
    (x0, x1), (y0, y1), (z0, z1) = [tuple(map(int, p.split("-"))) for p in k.split("_")]
    assert x1 - x0 == 512 and y1 - y0 == 512 and z1 - z0 == 16, k
    rows[z0][(x0, y0)] = (k, int(s), e)
zs = sorted(rows)
assert zs == list(range(0, 16 * len(zs), 16)), "z rows not contiguous from 0"
assert all(len(rows[z]) == 49 for z in zs), "incomplete chunk row"
n = len(zs)
lo, hi = 8, n - 9
sel = [zs[lo + round(i * (hi - lo) / 19)] for i in range(20)]
print("key\tsize_bytes\tmd5")
tot = 0
for z in sel:
    for y in range(0, 3584, 512):
        for x in range(0, 3584, 512):
            k, s, e = rows[z][(x, y)]
            tot += s
            print(k, s, e, sep="\t")
print(f"# {len(items)} keys listed, {n} rows (z 0..{zs[-1] + 16}); selected z0 = {sel}; {20 * 49} chunks, {tot} stored bytes", file=sys.stderr)
'
