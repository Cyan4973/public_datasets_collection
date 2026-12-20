#!/usr/bin/env bash
# Documents how sources.tsv was resolved (run 2026-12-20). Not part of the
# download path. Lists s3://oedi-data-lake/pvdaq/2023-solar-data-prize/9069_OEDI/data/
# anonymously (ListObjectsV2 with continuation tokens), keeps the 207
# 'Combiner DC Input_<II.CC>.01_DC CURRENT STRING 01 (A).csv' keys, sorts them
# by key (= by combiner id II.CC), takes every other one starting with the
# first (indices 0, 2, ..., 206 -> 104 files), and prints sources.tsv rows
# (size and single-part MD5 ETag from the listing) to stdout.
#
# Usage: bash scripts/discover.sh > /tmp/sources.tsv && diff /tmp/sources.tsv sources.tsv
set -euo pipefail

work="$(mktemp -d /tmp/pvdaq9069_discover.XXXXXX)"
base="https://oedi-data-lake.s3.amazonaws.com/?list-type=2&prefix=pvdaq/2023-solar-data-prize/9069_OEDI/data/"
next_page_marker=""
page=0
while :; do
  url="$base"
  if [[ -n "$next_page_marker" ]]; then
    url="$base&continuation-token=$(python3 -I -c 'import sys, urllib.parse; print(urllib.parse.quote(sys.argv[1], safe=""))' "$next_page_marker")"
  fi
  curl --fail --silent --show-error --max-time 120 -o "$work/page$page.xml" "$url"
  next_page_marker="$(python3 -I -c 'import re, sys; m = re.search(r"<NextContinuationToken>(.*?)</NextContinuationToken>", open(sys.argv[1]).read()); print(m.group(1) if m else "")' "$work/page$page.xml")"
  page=$((page + 1))
  [[ -n "$next_page_marker" ]] || break
done

python3 -I - "$work" <<'PY'
import glob, html, re, sys
rows = []
for p in sorted(glob.glob(sys.argv[1] + "/page*.xml")):
    t = open(p, encoding="utf-8").read()
    for m in re.finditer(r"<Key>(.*?)</Key><LastModified>.*?</LastModified><ETag>(.*?)</ETag><Size>(\d+)</Size>", t):
        rows.append((html.unescape(m.group(1)), html.unescape(m.group(2)).strip('"'), int(m.group(3))))
s01 = sorted(r for r in rows
             if "/9069_Combiner DC Input_" in r[0] and r[0].endswith("_DC CURRENT STRING 01 (A).csv"))
assert len(s01) == 207, len(s01)
print("kind\tcombiner\tkey\tfilename\tsize_bytes\tmd5_etag\turl")
print("system_metadata\t-\tpvdaq/2023-solar-data-prize/9069_OEDI/metadata/9069_system_metadata.json\t"
      "9069_system_metadata.json\t2245849\tbba28f119046a6bf567401e5b565fac2\t"
      "https://oedi-data-lake.s3.amazonaws.com/pvdaq/2023-solar-data-prize/9069_OEDI/metadata/9069_system_metadata.json")
for key, etag, size in s01[0::2]:
    cid = re.search(r"_(\d\d\.\d\d)\.01_DC CURRENT", key).group(1)
    url = "https://oedi-data-lake.s3.amazonaws.com/" + key.replace(" ", "%20")
    print("string01_csv\t%s\t%s\tcombiner_%s_string_01.csv\t%d\t%s\t%s" % (cid, key, cid, size, etag, url))
PY
rm -rf "$work"
