#!/usr/bin/env python3
"""Resolve the pinned file list (sources.tsv) from saved HelioCloud S3 listings.

Used only by discover.sh (a documentation/maintenance step; download.sh reads
the committed sources.tsv and never re-lists).

Subcommands:
  next-token <xml>            print the NextContinuationToken of one
                              ListObjectsV2 page (empty if none)
  select <listing_dir> <out>  parse every saved page, apply the selection rule
                              and write sources.tsv

Selection rule (deterministic):
  * keys mms1_feeps_brst_l2_electron_<YYYYMMDDhhmmss>_v<X.Y.Z>.cdf under the
    month prefixes 2015/09 .. 2016/04 (MMS Phase 1, FEEPS accumulation constant
    c ~ 3.31 s^-1);
  * keep a burst start time only if its sole version on the mirror is v7.1.1;
  * per UTC calendar day, keep the earliest such start time.
"""
from __future__ import annotations

import collections
import pathlib
import re
import sys
import xml.etree.ElementTree as ET

NS = "{http://s3.amazonaws.com/doc/2006-03-01/}"
KEY_RE = re.compile(
    r"^spdf/cdaweb/data/mms/mms1/feeps/brst/l2/electron/(\d{4})/(\d{2})/"
    r"mms1_feeps_brst_l2_electron_(\d{14})_v(\d+\.\d+\.\d+)\.cdf$")
MONTHS = ["2015/09", "2015/10", "2015/11", "2015/12",
          "2016/01", "2016/02", "2016/03", "2016/04"]
VERSION = "7.1.1"


def next_token(path: str) -> None:
    root = ET.parse(path).getroot()
    tok = root.find(f"{NS}NextContinuationToken")
    trunc = root.find(f"{NS}IsTruncated")
    if trunc is not None and trunc.text == "true" and tok is not None:
        print(tok.text)


def select(listing_dir: str, out: str) -> None:
    objects = {}
    for page in sorted(pathlib.Path(listing_dir).glob("*.xml")):
        root = ET.parse(page).getroot()
        for c in root.findall(f"{NS}Contents"):
            key = c.find(f"{NS}Key").text
            m = KEY_RE.match(key)
            if not m:
                continue
            year, month, start, version = m.groups()
            if f"{year}/{month}" not in MONTHS or start[:6] != year + month:
                continue
            etag = c.find(f"{NS}ETag").text.strip('"')
            size = int(c.find(f"{NS}Size").text)
            objects[key] = (start, version, size, etag)
    versions = collections.defaultdict(set)
    for start, version, _s, _e in objects.values():
        versions[start].add(version)
    per_day = {}
    for key, (start, version, size, etag) in sorted(objects.items(), key=lambda kv: kv[1][0]):
        if versions[start] != {VERSION}:
            continue
        day = start[:8]
        if day not in per_day:
            per_day[day] = (start, key, size, etag)
    months_seen = collections.Counter(s[:6] for s, *_ in per_day.values())
    with open(out, "w", encoding="ascii") as fh:
        fh.write("start\tkey\tsize\ts3_etag\n")
        for day in sorted(per_day):
            start, key, size, etag = per_day[day]
            fh.write(f"{start}\t{key}\t{size}\t{etag}\n")
    total = sum(v[2] for v in per_day.values())
    multi = sum(1 for v in versions.values() if len(v) > 1)
    print(f"objects={len(objects)} start_times={len(versions)} multi_version_starts={multi} "
          f"selected={len(per_day)} bytes={total} per_month={dict(sorted(months_seen.items()))}")


def main() -> None:
    if len(sys.argv) >= 3 and sys.argv[1] == "next-token":
        next_token(sys.argv[2])
    elif len(sys.argv) == 4 and sys.argv[1] == "select":
        select(sys.argv[2], sys.argv[3])
    else:
        sys.exit(__doc__)


if __name__ == "__main__":
    main()
