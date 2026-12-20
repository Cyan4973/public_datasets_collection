#!/usr/bin/env python3
"""Regenerate scripts/shards.tsv and scripts/years.tsv for the FDIC SOD recipe.

Network I/O is done with curl (subprocess) so the script honours ~/.curlrc
proxies like download.sh. Only small count probes are made (limit=0).

For every survey YEAR in 1994..2026 it records the API year total, then splits
the CERT axis [0, 99999] by bisection until every shard 'YEAR:y AND
CERT:[lo TO hi]' holds at most 10,000 rows (the API page limit), so each shard
is fetched in ONE request without offset paging (sort ties on CERT make offset
paging non-deterministic). The shard totals must add up to the year total.

Usage: python3 -I discover.py --out-dir <scripts dir>
"""
import argparse
import json
import subprocess
import sys
import time
import urllib.parse

API = "https://api.fdic.gov/banks/sod"
YEARS = range(1994, 2027)
CERT_MIN, CERT_MAX = 0, 99999
PAGE_LIMIT = 10000


def count(filters):
    q = urllib.parse.urlencode(
        {"filters": filters, "fields": "CERT", "limit": "0", "format": "json"},
        quote_via=urllib.parse.quote)
    for attempt in range(6):
        p = subprocess.run(["curl", "-sS", "-f", "--max-time", "60", API + "?" + q],
                           capture_output=True)
        if p.returncode == 0:
            d = json.loads(p.stdout)
            time.sleep(0.25)
            return int(d["meta"]["total"])
        time.sleep(2 + 3 * attempt)
    sys.exit("count failed for %r: %s" % (filters, p.stderr.decode(errors="replace")))


def shards_for(year, lo, hi, n=None):
    if n is None:
        n = count("YEAR:%d AND CERT:[%d TO %d]" % (year, lo, hi))
    if n == 0:
        return []
    if n <= PAGE_LIMIT:
        return [(lo, hi, n)]
    if lo == hi:
        sys.exit("single CERT %d in %d has %d > %d rows" % (lo, year, n, PAGE_LIMIT))
    mid = (lo + hi) // 2
    left = shards_for(year, lo, mid)
    nl = sum(s[2] for s in left)
    right = shards_for(year, mid + 1, hi, n - nl) if n - nl > 0 else []
    # the right half count is implied; re-check it explicitly when it is a leaf
    return left + right


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out-dir", required=True)
    a = ap.parse_args()
    grand = count("YEAR:[1900 TO 2100]")
    years, shards = [], []
    for y in YEARS:
        t = count("YEAR:%d" % y)
        if t <= 0:
            sys.exit("year %d has no rows" % y)
        sh = shards_for(y, CERT_MIN, CERT_MAX, t)
        # explicit re-count of every shard (the implied right-half counts are
        # confirmed here, so every pinned number comes from a direct query)
        checked = []
        for lo, hi, n in sh:
            m = count("YEAR:%d AND CERT:[%d TO %d]" % (y, lo, hi))
            if m != n:
                sys.exit("shard recount mismatch %d [%d,%d]: %d vs %d" % (y, lo, hi, m, n))
            checked.append((lo, hi, m))
        if sum(s[2] for s in checked) != t:
            sys.exit("year %d shard sum != total %d" % (y, t))
        years.append((y, t))
        shards += [(y,) + s for s in checked]
        print("year", y, "total", t, "shards", len(checked), flush=True)
    if sum(t for _, t in years) != grand:
        sys.exit("sum of years %d != grand total %d" % (sum(t for _, t in years), grand))
    with open(a.out_dir + "/years.tsv", "w") as f:
        f.write("year\ttotal_rows\n")
        for y, t in years:
            f.write("%d\t%d\n" % (y, t))
    with open(a.out_dir + "/shards.tsv", "w") as f:
        f.write("year\tcert_lo\tcert_hi\texpected_rows\n")
        for y, lo, hi, n in shards:
            f.write("%d\t%d\t%d\t%d\n" % (y, lo, hi, n))
    print("grand_total", grand, "shards", len(shards))


if __name__ == "__main__":
    main()
