#!/usr/bin/env python3
"""Resolve the KNMI uurgegevens 2011-2020 station-decade zips from the landing page.

Usage: discover.py <landing.html> <out.tsv>

The landing page https://www.knmi.nl/nederland-nu/klimatologie/uurgegevens is
one HTML table per station: a header cell '<th ...>260 - De Bilt</th>' followed
by protocol-relative single-quoted links
  <a href='//cdn.knmi.nl/knmi/map/page/klimatologie/gegevens/uurgegevens/uurgeg_260_2011-2020.zip'>
one per decade (1951-1960 ... 2021-2030). Only the complete, frozen decade
2011-2020 is selected (2021-2030 files are regenerated daily; earlier decades
include the human-observer era, see README). Output columns:
  file_name  station_id  station_name  url
sorted by station id. No network access; the HTML is fetched by download.sh.
"""
from __future__ import annotations

import html
import re
import sys

DECADE = "2011-2020"
CDN_PREFIX = "//cdn.knmi.nl/knmi/map/page/klimatologie/gegevens/uurgegevens/"
TH_RE = re.compile(r"<th\b[^>]*>\s*(\d{3})\s*-\s*([^<]+?)\s*</th>", re.S)
HREF_RE = re.compile(r"""href=['"](//cdn\.knmi\.nl/[^'"]*?/uurgeg_(\d{3})_(\d{4}-\d{4})\.zip)['"]""")


def main() -> int:
    if len(sys.argv) != 3:
        print(__doc__, file=sys.stderr)
        return 2
    text = open(sys.argv[1], encoding="utf-8", errors="replace").read()
    names = {}
    for m in TH_RE.finditer(text):
        names[m.group(1)] = html.unescape(m.group(2)).strip()
    all_hrefs = HREF_RE.findall(text)
    if len(all_hrefs) < 200:
        raise SystemExit(f"landing page lists only {len(all_hrefs)} uurgeg zip hrefs (expected ~280); page layout changed?")
    rows = {}
    for url, stn, decade in all_hrefs:
        if decade != DECADE:
            continue
        if not url.startswith(CDN_PREFIX):
            raise SystemExit(f"unexpected href location {url}")
        fname = url.rsplit("/", 1)[1]
        if stn not in names:
            raise SystemExit(f"no station name header for {stn}")
        rows[fname] = (stn, names[stn], "https:" + url)
    if not 40 <= len(rows) <= 70:
        raise SystemExit(f"{len(rows)} {DECADE} files found (expected ~50)")
    with open(sys.argv[2], "w", encoding="utf-8") as fh:
        fh.write("file_name\tstation_id\tstation_name\turl\n")
        for fname in sorted(rows, key=lambda f: int(rows[f][0])):
            stn, name, url = rows[fname]
            fh.write(f"{fname}\t{stn}\t{name}\t{url}\n")
    print(f"discovered {len(rows)} {DECADE} station files out of {len(all_hrefs)} uurgeg hrefs")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
