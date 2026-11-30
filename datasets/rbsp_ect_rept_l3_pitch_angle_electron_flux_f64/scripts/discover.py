#!/usr/bin/env python3
"""Authoring helper for discover.sh: parse S3 ListObjectsV2 pages of the
RBSP-A REPT L3 'sectors' rel03 prefix and write sources.tsv.

  next-token PAGE            print NextContinuationToken (empty if last page)
  select --pages P... --count N --out TSV
      keep keys rbspa_rel03_ect-rept-sci-l3_YYYYMMDD_vX.Y.Z.cdf dated
      2013-01-01 or later (the 2012 commissioning months are excluded), one
      key per day (fatal otherwise), sort by date, and take indexes
      floor((2k+1)*M/(2N)), k = 0..N-1, of the M keys.
"""
from __future__ import annotations

import argparse
import html
import re
import sys
from pathlib import Path

PREFIX = "spdf/cdaweb/data/rbsp/rbspa/l3/ect/rept/sectors/rel03/"
KEY_RE = re.compile(re.escape(PREFIX) + r"(\d{4})/rbspa_rel03_ect-rept-sci-l3_(\d{8})_(v\d+\.\d+\.\d+)\.cdf$")
FIRST_DATE = "20130101"


def contents(text: str):
    for c in re.findall(r"<Contents>(.*?)</Contents>", text, re.S):
        key = html.unescape(re.search(r"<Key>(.*?)</Key>", c).group(1))
        size = int(re.search(r"<Size>(\d+)</Size>", c).group(1))
        etag = html.unescape(re.search(r"<ETag>(.*?)</ETag>", c).group(1)).strip('"')
        lm = re.search(r"<LastModified>(.*?)</LastModified>", c).group(1)
        yield key, size, etag, lm


def main() -> int:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    t = sub.add_parser("next-token")
    t.add_argument("page")
    s = sub.add_parser("select")
    s.add_argument("--pages", nargs="+", required=True)
    s.add_argument("--count", type=int, required=True)
    s.add_argument("--out", required=True)
    a = ap.parse_args()
    if a.cmd == "next-token":
        m = re.search(r"<NextContinuationToken>([^<]+)</NextContinuationToken>", Path(a.page).read_text())
        print(html.unescape(m.group(1)) if m else "")
        return 0
    days: dict[str, tuple] = {}
    total = 0
    for p in a.pages:
        for key, size, etag, lm in contents(Path(p).read_text()):
            total += 1
            m = KEY_RE.match(key)
            if not m:
                raise SystemExit(f"unexpected key {key}")
            year, day, version = m.groups()
            if day[:4] != year:
                raise SystemExit(f"key {key} in wrong year directory")
            if not re.fullmatch(r"[0-9a-f]{32}", etag):
                raise SystemExit(f"unexpected (multipart?) ETag {etag} for {key}")
            if day in days:
                raise SystemExit(f"two keys for {day}")
            days[day] = (day, version, key, size, etag, lm)
    eligible = [days[d] for d in sorted(days) if d >= FIRST_DATE]
    m_ = len(eligible)
    idx = [((2 * k + 1) * m_) // (2 * a.count) for k in range(a.count)]
    with open(a.out, "w") as f:
        f.write("date\tversion\tkey\tsize_bytes\ts3_etag\tlast_modified\n")
        for i in idx:
            f.write("\t".join(str(x) for x in eligible[i]) + "\n")
    print(f"listed {total} keys, {len(days)} days, {m_} eligible from {FIRST_DATE}; selected {a.count}",
          file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
