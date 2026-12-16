#!/usr/bin/env python3
"""Documentation of how files.tsv was resolved (run 2026-12-16; not part of download/build).

1. Crawl the anonymous IRSA Apache listings
   https://irsa.ipac.caltech.edu/data/SOFIA/HAWC_PLUS/<OCxx>/<date_Fnnn>/raw/<rN>/data/si/<date>/
   for all 17 observing cycles (134 flights, 20,653 *_RAW.fits files). Network I/O via curl.
2. Keep IMA files of the band-A, open-HWP configuration (*_IMA_*_HAWA_HWPOpen_RAW.fits,
   1,087 files) listed at <= 250 MB (most IMA files are 430-680 MB).
3. Range-GET the first 1,179,648 bytes of each of the 50 candidates and parse the primary,
   Configuration and Timestream headers. Keep INSTMODE=OTFMAP (drop C2N chop-nod),
   INSTCFG=TOTAL_INTENSITY, SPECTEL1=HAW_A, SPECTEL2=HAW_HWP_Open, CHOPPING=F,
   SMPLFREQ=203.252 Hz, Timestream TTYPE1=SQ1Feedback TFORM1=5248J NAXIS1=31949;
   scan all those header cards for restrictive notices (none found).
4. Select at most two files per flight, spread over as many cycles as possible, so that
   total SQ1Feedback bytes (NAXIS2 * 20,992) stay below ~0.9 GB: 10 files, 8 cycles,
   10 flights, 41,400 frames. Exact sizes from HTTP HEAD Content-Length.

usage: discover.py crawl > all_raw.tsv      (url <TAB> listed size)
"""
import concurrent.futures as cf
import re
import subprocess
import sys

BASE = "https://irsa.ipac.caltech.edu/data/SOFIA/HAWC_PLUS/"
ROW = re.compile(r'href="([^"?/][^"]*)".*?(\d{4}-\d\d-\d\d \d\d:\d\d)\s+([0-9.]+[KMG]?|-)')


def listing(url):
    r = subprocess.run(["curl", "-s", "--max-time", "90", url], capture_output=True, text=True)
    return [(m.group(1), m.group(3)) for m in map(ROW.search, r.stdout.splitlines()) if m]


def walk(url, depth=0):
    out = []
    for name, size in listing(url):
        if name.endswith("/") and name != "proc/" and depth < 6:
            out += walk(url + name, depth + 1)
        elif name.endswith("_RAW.fits"):
            out.append((url + name, size))
    return out


def main():
    if sys.argv[1:] != ["crawl"]:
        sys.stderr.write(__doc__)
        return 2
    flights = []
    for cyc, _ in listing(BASE):
        if cyc.startswith("OC"):
            flights += [BASE + cyc + f for f, _ in listing(BASE + cyc) if f.endswith("/")]
    with cf.ThreadPoolExecutor(6) as ex:
        for res in ex.map(walk, flights):
            for u, s in res:
                print("%s\t%s" % (u, s))
    return 0


if __name__ == "__main__":
    sys.exit(main())
