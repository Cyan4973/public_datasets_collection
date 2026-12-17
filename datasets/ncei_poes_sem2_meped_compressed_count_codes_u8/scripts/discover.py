#!/usr/bin/env python3
"""Authoring-time helper for discover.sh (metadata only; download.sh never runs it).

Subcommands
  satdirs  YEAR_LISTING            print SEM-2 satellite subdirectories of one year listing
  select   --work DIR --out TSV    deterministic day selection, one satellite-day per
                                   (satellite, calendar quarter), sizes from curl HEAD

Selection rule (documented in README.md):
  * SEM-2 satellites only: noaa15, noaa16, noaa17, noaa18, noaa19, metop02
    (noaa12/noaa14 directories hold SEM-1 data and are ignored).
  * For each (satellite, year, quarter) the day files present in the directory
    listing are ranked by distance from the 15th of the quarter's middle month
    (Feb/May/Aug/Nov 15), ties to the earlier date.
  * Candidates are HEADed in rank order; the first whose Content-Length is a
    multiple of 2544 and holds >= MIN_RECORDS records is selected. At most
    MAX_TRIES candidates are tried; a quarter with no acceptable day is skipped.
    Files whose listing size column is below 6.2 MiB (e.g. "0" or "6.1M") are
    not HEADed at all, since they cannot hold 2600 records.
"""
import argparse
import datetime as dt
import os
import re
import subprocess
import sys

BASE = "https://www.ncei.noaa.gov/data/poes-metop-space-environment-monitor/access/l0b/v01r00/"
SEM2_SATS = {"noaa15": "n15", "noaa16": "n16", "noaa17": "n17", "noaa18": "n18",
             "noaa19": "n19", "metop02": "m02"}
RECORD = 2544
MIN_RECORDS = 2600
MAX_TRIES = 30
LISTED_MIN = 6.2 * (1 << 20)  # pre-filter only; 2600 records = 6.31 MiB


def satdirs(path):
    text = open(path, encoding="latin-1").read()
    found = sorted(set(re.findall(r'href="([a-z0-9]+)/"', text)))
    for d in found:
        if d in SEM2_SATS:
            print(d)


def head_once(url):
    out = subprocess.run(
        ["curl", "--silent", "--show-error", "--head", "--location", "--max-time", "60",
         "--retry", "5", "--retry-delay", "3", url],
        check=True, capture_output=True, text=True, stdin=subprocess.DEVNULL).stdout
    # keep the headers of the last HTTP response (after proxy CONNECT / redirects)
    status, hdr = "", {}
    for line in out.splitlines():
        if line.startswith("HTTP/"):
            status, hdr = line.strip(), {}
        elif ":" in line:
            k, v = line.split(":", 1)
            hdr[k.strip().lower()] = v.strip()
    if " 200" not in status:
        raise RuntimeError(f"HEAD {url}: status={status!r}")
    # NCEI omits Content-Length on its zero-byte day files
    return int(hdr.get("content-length", "0")), hdr.get("last-modified", "")


def head(url):
    for attempt in range(5):
        try:
            return head_once(url)
        except (RuntimeError, subprocess.CalledProcessError) as exc:
            print(f"  retry {attempt + 1}: {exc}", file=sys.stderr, flush=True)
    return head_once(url)


def select(work, out_path):
    rows = []
    listings = sorted(f for f in os.listdir(work) if re.fullmatch(r"list_\d{4}_[a-z0-9]+\.html", f))
    for fn in listings:
        year, sat = re.fullmatch(r"list_(\d{4})_([a-z0-9]+)\.html", fn).groups()
        if sat not in SEM2_SATS:
            continue
        code = SEM2_SATS[sat]
        text = open(os.path.join(work, fn), encoding="latin-1").read()
        names = sorted(set(re.findall(rf'href="(poes_{code}_({year}\d{{4}})\.bin)"', text)))
        # listing size column (Apache "6.5M" style, MiB); used only to skip
        # obviously short/empty files before the exact HEAD check
        listed = {}
        for name, sz in re.findall(rf'href="(poes_{code}_{year}\d{{4}}\.bin)".*?<td[^>]*>[^<]*</td><td[^>]*>\s*([0-9.]+[KMG]?)\s*</td>', text):
            mult = {"K": 1 << 10, "M": 1 << 20, "G": 1 << 30}.get(sz[-1], 1)
            listed[name] = float(sz.rstrip("KMG")) * mult
        byq = {}
        for name, ymd in names:
            if listed.get(name, 1e12) < LISTED_MIN:
                continue
            d = dt.date(int(ymd[:4]), int(ymd[4:6]), int(ymd[6:]))
            byq.setdefault((d.month - 1) // 3 + 1, []).append((d, name))
        for q in sorted(byq):
            target = dt.date(int(year), 3 * q - 1, 15)
            ranked = sorted(byq[q], key=lambda t: (abs((t[0] - target).days), t[0]))
            chosen = None
            for d, name in ranked[:MAX_TRIES]:
                url = f"{BASE}{year}/{sat}/{name}"
                size, lm = head(url)
                ok = size % RECORD == 0 and size // RECORD >= MIN_RECORDS
                print(f"  {sat} {year}Q{q} {name} size={size} records={size / RECORD:.2f} {'OK' if ok else 'reject'}",
                      file=sys.stderr, flush=True)
                if ok:
                    chosen = (sat, code, year, q, d.isoformat(), name, f"{year}/{sat}/{name}", size, lm)
                    break
            if chosen is None:
                print(f"  {sat} {year}Q{q}: no acceptable day in {min(len(ranked), MAX_TRIES)} tries; skipped",
                      file=sys.stderr, flush=True)
            else:
                rows.append(chosen)
    rows.sort(key=lambda r: (r[0], r[4]))
    with open(out_path, "w", encoding="utf-8") as fh:
        fh.write("satellite\tsat_code\tyear\tquarter\tdate\tfile\tpath\tsize_bytes\tlast_modified\tsha256\n")
        for r in rows:
            fh.write("\t".join(str(x) for x in r) + "\t-\n")
    print(f"selected {len(rows)} satellite-days, {sum(r[7] for r in rows)} bytes", file=sys.stderr)


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    s1 = sub.add_parser("satdirs")
    s1.add_argument("listing")
    s2 = sub.add_parser("select")
    s2.add_argument("--work", required=True)
    s2.add_argument("--out", required=True)
    a = ap.parse_args()
    if a.cmd == "satdirs":
        satdirs(a.listing)
    else:
        select(a.work, a.out)


if __name__ == "__main__":
    main()
