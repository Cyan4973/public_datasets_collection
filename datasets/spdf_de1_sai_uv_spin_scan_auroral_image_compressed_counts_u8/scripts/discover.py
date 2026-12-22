#!/usr/bin/env python3
"""Parse S3 ListObjectsV2 pages of the DE-1 SAI UV prefix (discover.sh).

  next-token PAGE.xml        print NextContinuationToken (empty when done)
  select --out TSV PAGES...  pick N_DAYS daily CDFs evenly spaced over the
                             sorted key list: index floor((2j+1)*n/(2*N_DAYS))
"""
import argparse
import re
import sys
import xml.etree.ElementTree as ET

NS = {"s": "http://s3.amazonaws.com/doc/2006-03-01/"}
PREFIX = "spdf/cdaweb/data/de/de1/images_sai/uv_sai_cdaweb/"
KEY_RE = re.compile(re.escape(PREFIX) + r"(\d{4})/de_uv_sai_(\d{8})_v01\.cdf")
N_DAYS = 400


def main() -> int:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    t = sub.add_parser("next-token")
    t.add_argument("page")
    s = sub.add_parser("select")
    s.add_argument("--out", required=True)
    s.add_argument("pages", nargs="+")
    a = ap.parse_args()
    if a.cmd == "next-token":
        r = ET.parse(a.page).getroot()
        if r.find("s:IsTruncated", NS).text == "true":
            print(r.find("s:NextContinuationToken", NS).text)
        return 0
    rows = []
    for p in a.pages:
        for c in ET.parse(p).getroot().findall("s:Contents", NS):
            key = c.find("s:Key", NS).text
            m = KEY_RE.fullmatch(key)
            if not m:
                continue
            if m.group(1) != m.group(2)[:4]:
                raise SystemExit(f"year folder mismatch: {key}")
            rows.append((m.group(2), key, int(c.find("s:Size", NS).text),
                         c.find("s:ETag", NS).text.strip('"'), c.find("s:LastModified", NS).text))
    rows.sort()
    if len({r[0] for r in rows}) != len(rows):
        raise SystemExit("duplicate dates in listing")
    n = len(rows)
    pick = [rows[((2 * j + 1) * n) // (2 * N_DAYS)] for j in range(N_DAYS)]
    with open(a.out, "w") as f:
        f.write("date\tkey\tsize_bytes\tetag\tlast_modified\n")
        for r in pick:
            f.write("\t".join(str(x) for x in r) + "\n")
    print(f"listed {n} daily CDFs ({rows[0][0]}..{rows[-1][0]}), selected {len(pick)}, "
          f"{sum(r[2] for r in pick)} bytes whole-file", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
