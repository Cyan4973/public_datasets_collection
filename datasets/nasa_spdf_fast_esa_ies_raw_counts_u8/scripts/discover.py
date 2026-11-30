#!/usr/bin/env python3
"""Authoring helper for discover.sh: parse S3 ListObjectsV2 pages of the
FAST ESA L2 ion-survey prefix and write sources.tsv.

  next-token PAGE            print NextContinuationToken (empty if last page)
  select --pages P... --count N --out TSV
      keep keys .../ies/YYYY/MM/fa_esa_l2_ies_<yyyyMMddHHmmss>_<orbit>_v02.cdf
      whose start time is in [1996-01-01, 2010-01-01) (the whole mission; the
      32 angle x 48 energy mode_ind = 0 ion geometry exists in every year,
      see README), one key per orbit (fatal otherwise), sort by start time,
      and take indexes floor((2k+1)*M/(2N)), k = 0..N-1, of the M keys.
"""
from __future__ import annotations

import argparse
import html
import re
import sys
from pathlib import Path

PREFIX = "spdf/cdaweb/data/fast/esa/l2/ies/"
KEY_RE = re.compile(re.escape(PREFIX) + r"(\d{4})/(\d{2})/fa_esa_l2_ies_(\d{14})_(\d{5})_v02\.cdf$")
FIRST = "19960101000000"
END = "20100101000000"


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
    orbits: dict[str, tuple] = {}
    total = 0
    for p in a.pages:
        for key, size, etag, lm in contents(Path(p).read_text()):
            total += 1
            m = KEY_RE.match(key)
            if not m:
                raise SystemExit(f"unexpected key {key}")
            year, month, start, orbit = m.groups()
            if start[:4] != year or start[4:6] != month:
                raise SystemExit(f"key {key} in wrong year/month directory")
            if not re.fullmatch(r"[0-9a-f]{32}(-[0-9]+)?", etag):
                raise SystemExit(f"unexpected ETag {etag} for {key}")
            if orbit in orbits:
                raise SystemExit(f"two keys for orbit {orbit}")
            orbits[orbit] = (start, orbit, key, size, etag, lm)
    eligible = sorted((v for v in orbits.values() if FIRST <= v[0] < END), key=lambda v: v[0])
    m_ = len(eligible)
    idx = [((2 * k + 1) * m_) // (2 * a.count) for k in range(a.count)]
    with open(a.out, "w") as f:
        f.write("start\torbit\tkey\tsize_bytes\ts3_etag\tlast_modified\n")
        for i in idx:
            f.write("\t".join(str(x) for x in eligible[i]) + "\n")
    print(f"listed {total} keys, {len(orbits)} orbits, {m_} eligible in [{FIRST}, {END}); "
          f"selected {a.count}, {sum(eligible[i][3] for i in idx)} bytes", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
