#!/usr/bin/env python3
"""Select the pinned TWINS-2 L1 imager days from saved S3 ListObjectsV2 pages.

Usage: discover.py LISTING_DIR OUT_TSV

LISTING_DIR holds list_<year>.xml, one anonymous ListObjectsV2 response per
year prefix spdf/cdaweb/data/twins/twins2/imager/<year>/ (each year has fewer
than 1,000 keys, so one page per year; a truncated page is fatal).

Selection rule (deterministic): every key twins2_l1_imager_YYYYMMDDhh_vNN.cdf
of all years, sorted by key (= by date; one file per date), then N_PICK keys at
list positions floor((k + 0.5) * n / N_PICK), k = 0..N_PICK-1, i.e. evenly
spaced over the whole TWINS-2 archive (May 2008 - Dec 2016) in archive order.
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

N_PICK = 50
KEY_RE = re.compile(r"^spdf/cdaweb/data/twins/twins2/imager/(\d{4})/"
                    r"twins2_l1_imager_(\d{8})(\d{2})_v(\d{2})\.cdf$")


def contents(text: str):
    if re.search(r"<IsTruncated>true</IsTruncated>", text):
        raise SystemExit("truncated listing page; selection would be incomplete")
    for block in re.findall(r"<Contents>(.*?)</Contents>", text, re.S):
        key = re.search(r"<Key>(.*?)</Key>", block).group(1)
        etag = re.search(r"<ETag>(.*?)</ETag>", block).group(1)
        etag = etag.replace("&quot;", "").strip('"')
        size = int(re.search(r"<Size>(\d+)</Size>", block).group(1))
        lm = re.search(r"<LastModified>(.*?)</LastModified>", block).group(1)
        yield key, size, etag, lm


def main() -> int:
    listing, out = Path(sys.argv[1]), Path(sys.argv[2])
    rows = []
    for page in sorted(listing.glob("list_*.xml")):
        for key, size, etag, lm in contents(page.read_text(encoding="utf-8")):
            m = KEY_RE.match(key)
            if not m:
                raise SystemExit(f"unexpected key {key}")
            if m.group(1) != m.group(2)[:4]:
                raise SystemExit(f"key year mismatch {key}")
            if not re.fullmatch(r"[0-9a-f]{32}", etag):
                raise SystemExit(f"{key}: ETag {etag} is not a single-part MD5")
            rows.append((m.group(2), m.group(3), "v" + m.group(4), key, size, etag, lm))
    rows.sort(key=lambda r: r[3])
    dates = [r[0] for r in rows]
    if len(set(dates)) != len(dates):
        raise SystemExit("more than one file for some date")
    n = len(rows)
    pick = [rows[(2 * k + 1) * n // (2 * N_PICK)] for k in range(N_PICK)]
    with open(out, "w") as f:
        f.write("date\tstart_hour\tversion\tkey\tsize\tetag\tlast_modified\n")
        for r in pick:
            f.write("\t".join(str(x) for x in r) + "\n")
    print(f"listed {n} TWINS-2 imager files ({dates[0]}..{dates[-1]}, "
          f"{sum(r[4] for r in rows)} bytes); picked {len(pick)}: "
          f"{sum(r[4] for r in pick)} bytes of whole objects")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
