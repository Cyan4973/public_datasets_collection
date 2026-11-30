#!/usr/bin/env python3
"""Parse one nemweb IIS DATA/ directory listing and print DISPATCHPRICE file parts.

Usage: parse_listing.py LISTING_HTML YYYYMM
Prints TSV rows: month, file_name (decoded), size_bytes, absolute_url (encoded).
Only the MMS table DISPATCHPRICE is kept (never PREDISPATCHPRICE or other
tables whose names merely contain the word).
"""
from __future__ import annotations

import re
import sys
from pathlib import Path
from urllib.parse import unquote

HOST = "https://nemweb.com.au"
ROW = re.compile(r"\s(\d+)\s+<A HREF=\"([^\"]+)\">([^<]+)</A>", re.IGNORECASE)


def main() -> int:
    html = Path(sys.argv[1]).read_text(encoding="utf-8", errors="replace")
    month = sys.argv[2]
    rows = []
    for size, href, _label in ROW.findall(html):
        name = unquote(href.rsplit("/", 1)[-1])
        legacy = re.fullmatch(r"PUBLIC_DVD_DISPATCHPRICE_(\d{6})010000\.zip", name)
        archive = re.fullmatch(r"PUBLIC_ARCHIVE#DISPATCHPRICE#FILE(\d{2})#(\d{6})010000\.zip", name)
        if legacy and legacy.group(1) == month:
            rows.append((1, name, int(size), HOST + href))
        elif archive and archive.group(2) == month:
            rows.append((int(archive.group(1)), name, int(size), HOST + href))
    if not rows:
        print(f"no DISPATCHPRICE file listed for {month}", file=sys.stderr)
        return 2
    rows.sort()
    parts = [r[0] for r in rows]
    if parts != list(range(1, len(rows) + 1)):
        print(f"non-contiguous DISPATCHPRICE parts for {month}: {parts}", file=sys.stderr)
        return 3
    for _part, name, size, url in rows:
        print(f"{month}\t{name}\t{size}\t{url}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
