#!/usr/bin/env python3
"""Turn a TfL cycling.data S3 ListObjectsV2 XML listing into sources.tsv.

Selection rule (pinned): JourneyDataExtract CSVs numbered 351..434, i.e. the
publisher extract files whose periods run from 2023-01-02 to 2025-12-31
(calendar years 2023-2025 in the new 11-column 'Total duration (ms)' schema).
File numbers are not unique (378 appears twice), so every file is keyed by its
S3 key, size and ETag.

Usage: discover.py <listing.xml> <out sources.tsv>
"""
import datetime as dt
import math
import re
import sys
import xml.etree.ElementTree as ET

NS = {"s": "http://s3.amazonaws.com/doc/2006-03-01/"}
KEY_RE = re.compile(
    r"usage-stats/(\d+)JourneyDataExtract(\d\d[A-Z][a-z]{2}\d{4})-(\d\d[A-Z][a-z]{2}\d{4})\.csv$"
)
FIRST, LAST = 351, 434
PART_SIZE = 17179870  # S3 multipart part size used by the publisher (HEAD ?partNumber=1)
EXPECTED_COUNT = 85
EXPECTED_BYTES = 4348435514
URL_BASE = "https://cycling.data.tfl.gov.uk/"


def parse_day(text: str) -> str:
    return dt.datetime.strptime(text, "%d%b%Y").date().isoformat()


def main() -> int:
    listing, out = sys.argv[1], sys.argv[2]
    root = ET.parse(listing).getroot()
    if root.findtext("s:IsTruncated", namespaces=NS) != "false":
        raise SystemExit("listing is truncated; paginate before selecting")
    rows = []
    for c in root.findall("s:Contents", NS):
        key = c.findtext("s:Key", namespaces=NS)
        m = KEY_RE.match(key or "")
        if not m:
            continue
        number = int(m.group(1))
        if not FIRST <= number <= LAST:
            continue
        size = int(c.findtext("s:Size", namespaces=NS))
        etag = c.findtext("s:ETag", namespaces=NS).strip('"')
        parts = int(etag.split("-")[1]) if "-" in etag else 1
        if parts > 1 and math.ceil(size / PART_SIZE) != parts:
            raise SystemExit(f"part count does not fit pinned part size: {key}")
        if parts == 1 and size > PART_SIZE:
            raise SystemExit(f"single-part ETag on a large object: {key}")
        rows.append((
            number, parse_day(m.group(2)), key, key.rsplit("/", 1)[1], size, etag,
            PART_SIZE if parts > 1 else 0,
            c.findtext("s:LastModified", namespaces=NS), parse_day(m.group(3)),
        ))
    rows.sort(key=lambda r: (r[0], r[1]))
    total = sum(r[4] for r in rows)
    if len(rows) != EXPECTED_COUNT or total != EXPECTED_BYTES:
        raise SystemExit(f"selection changed: files={len(rows)} bytes={total}")
    with open(out, "w", encoding="utf-8") as fh:
        fh.write("number\tkey\tfilename\tsize_bytes\tetag\tpart_size\tlast_modified\tperiod_start\tperiod_end\turl\n")
        for number, start, key, name, size, etag, ps, lm, end in rows:
            fh.write(f"{number}\t{key}\t{name}\t{size}\t{etag}\t{ps}\t{lm}\t{start}\t{end}\t{URL_BASE}{key}\n")
    print(f"wrote {out}: files={len(rows)} bytes={total}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
