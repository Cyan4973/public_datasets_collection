#!/usr/bin/env python3
"""Resolve the pinned plan (sources.tsv) from anonymous S3 ListObjectsV2 pages.

Usage: discover.py LISTING_DIR > sources.tsv
LISTING_DIR holds list_<YYYY>.xml for every selected year, each the response of
  https://ccrs-modis-albedo.s3.ca-central-1.amazonaws.com/?list-type=2&prefix=<YYYY>/Terra_MODIS_Snow_GrainSize

Selection rule (fixed): years 2001, 2004, ..., 2022 (every 3rd year) plus 2024,
composites starting Mar 11 and Apr 1 -> 18 files. 2025 is excluded because its
objects were written in a later batch (2026-02-13, different GDAL/GeoTIFF key
layout) than 2000-2024 (2025-12-04..06); 2000 is excluded because Terra MODIS
science data start in late Feb 2000. Mar 11 / Apr 1 sit in the Feb 21 - Apr 21
spring window, where the zero (no-snow/no-retrieval) share is lowest.
"""
import os
import re
import sys

YEARS = [2001, 2004, 2007, 2010, 2013, 2016, 2019, 2022, 2024]
DAYS = ["0311", "0401"]
ENTRY = re.compile(
    r"<Contents><Key>([^<]+)</Key><LastModified>([^<]+)</LastModified>"
    r"<ETag>(?:&quot;|\")([^&\"]+)(?:&quot;|\")</ETag>.*?<Size>(\d+)</Size>",
    re.S,
)


def parse_listing(path):
    text = open(path, encoding="utf-8").read()
    if "<IsTruncated>false</IsTruncated>" not in text:
        raise SystemExit("FATAL: %s is truncated or not a ListObjectsV2 page" % path)
    out = {}
    for m in ENTRY.finditer(text):
        out[m.group(1)] = (m.group(2), m.group(3), int(m.group(4)))
    return out


def main():
    d = sys.argv[1]
    print("order_index\tcomposite_date\tkey\tetag\tsize_bytes\tlast_modified")
    order = 0
    for y in YEARS:
        entries = parse_listing(os.path.join(d, "list_%d.xml" % y))
        if len(entries) < 30:
            raise SystemExit("FATAL: year %d lists only %d grain-size files" % (y, len(entries)))
        for day in DAYS:
            key = "%d/Terra_MODIS_Snow_GrainSize_1.0km_%d%s.tif" % (y, y, day)
            if key not in entries:
                raise SystemExit("FATAL: %s not listed" % key)
            lm, etag, size = entries[key]
            order += 1
            print("%d\t%d%s\t%s\t%s\t%d\t%s" % (order, y, day, key, etag, size, lm))


if __name__ == "__main__":
    main()
