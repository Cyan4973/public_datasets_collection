"""Day selection for the IMAGE RPI K0 plasmagram recipe (documents how
sources.tsv was resolved; run by discover.sh, not by download.sh).

Input: S3 ListObjectsV2 XML pages for spdf/cdaweb/data/image/rpi/rpi_k0/<year>/
(curl-fetched by discover.sh) and, in a second pass, the first 64 KiB of each
selected file (also curl-fetched) to read the Amplitude MaxRec.

Selection rule (deterministic): for every year 2000-2005 and every target date
in TARGETS, take the earliest im_k0_rpi_YYYYMMDD_v01.cdf whose date lies in
[target, target + 15 days) and whose object size is >= MIN_FILE_BYTES (to skip
fragmentary days with only a few soundings). IMAGE launched 2000-03-25 and
failed 2005-12-18, so 2000 has no January/March candidates.
"""

import argparse
import datetime
import glob
import os
import re
import struct
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import rpi_cdf  # noqa: E402

YEARS = range(2000, 2006)
TARGETS = [(1, 10), (3, 10), (5, 10), (7, 10), (9, 10), (11, 10)]
WINDOW_DAYS = 15
MIN_FILE_BYTES = 20_000_000
KEY_RE = re.compile(r"spdf/cdaweb/data/image/rpi/rpi_k0/(\d{4})/im_k0_rpi_(\d{8})_v(\d\d)\.cdf$")


def parse_listing(pages):
    rows = []
    for f in pages:
        t = open(f, encoding="utf-8").read()
        for c in re.findall(r"<Contents>(.*?)</Contents>", t, re.S):
            k = re.search(r"<Key>(.*?)</Key>", c).group(1)
            m = KEY_RE.match(k)
            if not m:
                continue
            ymd = m.group(2)
            d = datetime.date(int(ymd[:4]), int(ymd[4:6]), int(ymd[6:]))
            size = int(re.search(r"<Size>(.*?)</Size>", c).group(1))
            etag = re.search(r"<ETag>(.*?)</ETag>", c).group(1).replace("&quot;", "").strip('"')
            lm = re.search(r"<LastModified>(.*?)</LastModified>", c).group(1)
            rows.append((d, k, size, etag, lm))
    rows.sort()
    return rows


def select(rows):
    out = []
    for y in YEARS:
        for mo, dd in TARGETS:
            t = datetime.date(y, mo, dd)
            cand = [r for r in rows
                    if t <= r[0] < t + datetime.timedelta(days=WINDOW_DAYS)
                    and r[2] >= MIN_FILE_BYTES]
            if cand:
                out.append(cand[0])
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("mode", choices=["select", "pin"])
    ap.add_argument("--work", required=True)
    args = ap.parse_args()
    if args.mode == "select":
        rows = parse_listing(sorted(glob.glob(os.path.join(args.work, "list_*.xml"))))
        for d, k, size, etag, lm in select(rows):
            print(f"{d:%Y%m%d}\t{k}\t{size}\t{etag}\t{lm}")
        return
    # pin: add the Amplitude record count read from each fetched 64 KiB header
    print("date\tkey\tsize_bytes\tetag\tlast_modified\tamplitude_records")
    for line in open(os.path.join(args.work, "selected.tsv"), encoding="utf-8"):
        ymd, k, size, etag, lm = line.rstrip("\n").split("\t")
        hdr = os.path.join(args.work, "hdr", ymd)
        w = rpi_cdf.CDFWalker(rpi_cdf.SegmentStore(hdr, int(size)))
        w.read_header()
        a = w.zvars["Amplitude"]
        if a.data_type != 11 or tuple(a.dims) != (256, 128):
            raise SystemExit(f"{ymd}: unexpected Amplitude layout {a.data_type} {a.dims}")
        print(f"{ymd}\t{k}\t{size}\t{etag}\t{lm}\t{a.max_rec + 1}")


if __name__ == "__main__":
    main()
