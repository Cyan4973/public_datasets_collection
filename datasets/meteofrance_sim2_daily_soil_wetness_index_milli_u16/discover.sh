#!/usr/bin/env bash
# Documentation of how sources.tsv was resolved (not part of the run path).
# Lists the anonymous OVH S3 prefix behind the data.gouv.fr dataset
# 6569b27598256cc583c917a7 and prints key/size/ETag/LastModified for every
# 3rd complete year 1959..2022. Years 2023-2026 are excluded because the
# provider republishes the last four years every two weeks (pins would
# drift); 1958 (starts 1 Aug), 2026 and QUOT_SIM2_latest are partial.
set -euo pipefail
curl -fsS --max-time 60 "https://meteofrance.s3.sbg.io.cloud.ovh.net/?prefix=data/REF_CC/SIM/&delimiter=/" |
python3 -I -c '
import re, sys
s = sys.stdin.read()
rows = {}
for m in re.finditer(r"<Key>(.*?)</Key>.*?<LastModified>(.*?)</LastModified>.*?<ETag>(.*?)</ETag>.*?<Size>(\d+)</Size>", s, re.S):
    mm = re.match(r"data/REF_CC/SIM/QUOT_SIM2_(\d{4})\.csv\.gz$", m.group(1))
    if mm:
        et = m.group(3).replace("&#34;", "").replace("&quot;", "").strip("\"")
        rows[int(mm.group(1))] = (m.group(1), m.group(4), et, m.group(2))
print("year\tkey\tsize_bytes\tetag\tlast_modified")
for y in range(1959, 2023, 3):
    k, sz, et, lm = rows[y]
    print(f"{y}\t{k}\t{sz}\t{et}\t{lm}")
'
