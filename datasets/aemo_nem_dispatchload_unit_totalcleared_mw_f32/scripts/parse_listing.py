#!/usr/bin/env python3
"""Parse one nemweb IIS DATA/ directory listing and print DISPATCHLOAD file parts.

Usage: parse_listing.py LISTING_HTML YYYYMM
Prints TSV rows: month, part, file_name (decoded), size_bytes, "" (sha256 slot),
absolute_url (encoded, '#' as %23). Only the MMS table DISPATCHLOAD is kept
(never PREDISPATCHLOAD or other tables whose names merely contain the word).
Both naming eras are recognised: PUBLIC_DVD_DISPATCHLOAD_YYYYMM010000.zip
(before 2024-08) and PUBLIC_ARCHIVE#DISPATCHLOAD#FILEnn#YYYYMM010000.zip
(2024-08 onward, possibly several FILEnn parts in large months).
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
        legacy = re.fullmatch(r"PUBLIC_DVD_DISPATCHLOAD_(\d{6})010000\.zip", name)
        archive = re.fullmatch(r"PUBLIC_ARCHIVE#DISPATCHLOAD#FILE(\d{2})#(\d{6})010000\.zip", name)
        if legacy and legacy.group(1) == month:
            rows.append((1, name, int(size), HOST + href))
        elif archive and archive.group(2) == month:
            rows.append((int(archive.group(1)), name, int(size), HOST + href))
    if not rows:
        print(f"no DISPATCHLOAD file listed for {month}", file=sys.stderr)
        return 2
    rows.sort()
    parts = [r[0] for r in rows]
    if parts != list(range(1, len(rows) + 1)):
        print(f"non-contiguous DISPATCHLOAD parts for {month}: {parts}", file=sys.stderr)
        return 3
    for part, name, size, url in rows:
        url = url.replace("#", "%23")
        print(f"{month}\t{part}\t{name}\t{size}\t\t{url}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
