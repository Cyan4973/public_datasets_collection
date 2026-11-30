#!/usr/bin/env python3
"""Author-time helper for discover.sh: resolve the pinned product list.

Selection rule (fixed, documented in README): 24 hourly EDR tables in 2012,
two per month: day 05 at hour (2m-2) and day 20 at hour (2m+11) mod 24 for
month m = 1..12, so the hour of day (and with it the LRO orbit phase and
lunar local time under the ground track) steps through all 24 hours.

  discover_helper.py select --md5-list LIST              -> product<TAB>rel_dir lines
  discover_helper.py row --product P --rel-dir D --md5-list LIST --listing HTML --label LBL
                                                         -> one sources.tsv row
"""
import argparse
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import diviner_edr  # noqa: E402


def selection():
    out = []
    for m in range(1, 13):
        for day, hour in ((5, (2 * m - 2) % 24), (20, (2 * m + 11) % 24)):
            out.append(f"2012{m:02d}{day:02d}{hour:02d}")
    return out


def md5_map(path):
    res = {}
    with open(path, "r", encoding="ascii", errors="replace") as fh:
        for line in fh:
            m = re.match(r"^([0-9A-Fa-f]{32})\s+lrodlr_0001\\data\\(\d{4})\\(\d{6})\\(\d{8})\\(\d{10}_edr\.(?:tab|lbl))\s*$", line)
            if m:
                res[m.group(5)] = (m.group(1).lower(), f"{m.group(2)}/{m.group(3)}/{m.group(4)}")
    return res


def main():
    p = argparse.ArgumentParser()
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("select")
    s.add_argument("--md5-list", required=True)
    s = sub.add_parser("row")
    for k in ("product", "rel-dir", "md5-list", "listing", "label"):
        s.add_argument("--" + k, required=True)
    a = p.parse_args()
    md5s = md5_map(a.md5_list)
    if a.cmd == "select":
        for prod in selection():
            name = f"{prod}_edr.tab"
            if name not in md5s or f"{prod}_edr.lbl" not in md5s:
                sys.exit(f"FATAL: {name} or its label is absent from the MD5 list")
            print(f"{prod}\t{md5s[name][1]}")
        return
    html = open(a.listing, "r", encoding="ascii", errors="replace").read()
    m = re.search(r"\s(\d+)\s+<A HREF=\"[^\"]*/" + a.product + r"_edr\.tab\">", html)
    if not m:
        sys.exit(f"FATAL: {a.product}_edr.tab not in directory listing")
    size = int(m.group(1))
    lab = diviner_edr.parse_label(a.label)
    diviner_edr.check_label_dict(lab, a.product)
    if lab["file_records"] * diviner_edr.RECORD_BYTES != size:
        sys.exit(f"FATAL: listing size {size} != label FILE_RECORDS*RECORD_BYTES")
    print("\t".join([a.product, a.rel_dir, str(size), md5s[f"{a.product}_edr.tab"][0], str(lab["rows"]),
                     md5s[f"{a.product}_edr.lbl"][0], lab["start_time"], lab["stop_time"]]))


if __name__ == "__main__":
    main()
