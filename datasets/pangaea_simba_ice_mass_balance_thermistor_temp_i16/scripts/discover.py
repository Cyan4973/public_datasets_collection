#!/usr/bin/env python3
"""Turn a PANGAEA search JSON into 'pangaea_id<TAB>buoy<TAB>data_points' rows (see discover.sh)."""
import html
import json
import re
import sys

PAT = re.compile(r"^Temperature\s+measurements from (?:SIMBA-type sea ice mass balance buoy|"
                 r"the sea ice mass balance SIMBA) (\S+)$")

rows = []
for r in json.load(open(sys.argv[1], encoding="utf-8"))["results"]:
    h = r["html"]
    title = html.unescape(re.search(r"</strong>\s*(.*?)</a>", h, re.S).group(1)).strip()
    m = PAT.match(title)
    if not m:
        continue
    dp = int(re.search(r'Size:</td><td class="content">(\d+) data points', h).group(1))
    rows.append((int(r["URI"].rsplit(".", 1)[1]), m.group(1), dp))
print("pangaea_id\tbuoy\tdata_points")
for pid, buoy, dp in sorted(rows):
    print(f"{pid}\t{buoy}\t{dp}")
print(f"# {len(rows)} datasets", file=sys.stderr)
