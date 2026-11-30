#!/usr/bin/env python3
"""Turn saved NCEI Apache directory listings into the pinned sources.tsv.

Usage: parse_listing.py OUT_TSV REGION=LISTING.html [REGION=LISTING.html ...]

Keeps only plain total-ring-width Tucson files named ^[a-z]+[0-9]+\\.rwl$;
skips earlywood/latewood/density/other suffix variants (e, l, n, x, i, t, w,
p, b, d, c, h, ...) and the -noaa.rwl / -noaa.txt template files.
"""

import re
import sys

BASE = "https://www.ncei.noaa.gov/pub/data/paleo/treering/measurements"
ROW_RE = re.compile(
    r'<tr>\s*<td><a href="([^"]+)">[^<]*</a></td>\s*'
    r'<td align="right">([^<]*)</td>\s*<td align="right">([^<]*)</td>'
)
NAME_RE = re.compile(r"^[a-z]+[0-9]+\.rwl$")
# Listed .rwl files that hold no measurements (withdrawn-data notices with a
# Tucson header only); download validation would reject them on every pass.
#   northamerica/usa/ut528.rwl: 376-byte "will be re-posted" notice, no data.
PLACEHOLDERS = {("northamerica/usa", "ut528.rwl")}


def main():
    out = sys.argv[1]
    rows = []
    for arg in sys.argv[2:]:
        region, path = arg.split("=", 1)
        html = open(path, encoding="utf-8", errors="replace").read()
        n = 0
        for m in ROW_RE.finditer(html):
            name, modified, size = m.group(1), m.group(2).strip(), m.group(3).strip()
            if not NAME_RE.match(name) or (region, name) in PLACEHOLDERS:
                continue
            if not size.isdigit():
                raise SystemExit(f"non-exact size for {region}/{name}: {size!r}")
            rows.append((region, name, int(size), modified.replace(" ", "T"),
                         f"{BASE}/{region}/{name}"))
            n += 1
        if n == 0:
            raise SystemExit(f"no plain .rwl entries parsed for {region}")
        print(f"{region}\t{n}", file=sys.stderr)
    rows.sort()
    with open(out, "w") as fh:
        fh.write("region\tfilename\tsize_bytes\tlast_modified\turl\n")
        for r in rows:
            fh.write("\t".join(str(x) for x in r) + "\n")
    print(f"total\t{len(rows)}\t{sum(r[2] for r in rows)}", file=sys.stderr)


if __name__ == "__main__":
    main()
