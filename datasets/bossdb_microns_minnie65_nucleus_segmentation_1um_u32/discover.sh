#!/usr/bin/env bash
# Documents how scripts/chunks.tsv was resolved (2026-12-22): one anonymous S3
# ListObjectsV2 page of the 1024_1024_640 scale prefix (78 keys, not truncated).
# The ETag of each single-part object is the MD5 of its stored gzip bytes.
# Prints the table to stdout; it is not run by download.sh.
set -euo pipefail
PREFIX="iarpa_microns/minnie/minnie65/nuclei/1024_1024_640/"
curl --fail --silent --show-error --max-time 120 \
  "https://bossdb-open-data.s3.amazonaws.com/?list-type=2&prefix=$PREFIX" |
python3 -I -c '
import re, sys
t = sys.stdin.read()
assert "<IsTruncated>false</IsTruncated>" in t, "listing truncated"
items = re.findall(r"<Key>(.*?)</Key>.*?<ETag>&quot;(.*?)&quot;</ETag><Size>(\d+)</Size>", t)
def order(k):
    a = k.split("/")[-1].split("_")
    return tuple(int(p.split("-")[0]) for p in a[::-1])
items.sort(key=lambda r: order(r[0]))
print("key\tsize_bytes\tmd5")
for k, e, s in items:
    print(k.rsplit("/", 1)[-1], s, e, sep="\t")
print(f"# {len(items)} keys, {sum(int(s) for _, _, s in items)} bytes", file=sys.stderr)
'
