#!/usr/bin/env python3
"""Validate the downloaded BSH Wedel feeds and day logs (local files only).

usage: validate_download.py <DL_DIR> <pinned_files.tsv>

* The series feed and the 12 monthly feeds must carry the dl-de/by-2-0
  license in <rights>, and the day-log hrefs they list must equal the pinned
  day set (351 days of 2025; days absent upstream, e.g. 2025-03-15, are
  simply not listed and not pinned).
* Every pinned log must exist with the pinned size, start with an MMSI-like
  digit run, contain at least 100 lines ending in [1]/[2]/[3] whose ROT field
  matches the documented form, and stamp those lines with the file's day.
* Writes download_inventory.tsv (day, size, sha256) next to the logs.
"""
import hashlib
import re
import sys
from pathlib import Path

HREF_RE = re.compile(
    rb'href="https://gdi\.bsh\.de/de/data/AIS-data-for-ship-emission-measurement-on-the-mesurementsite-Wedel-(2025)-(\d\d)_(\d\d)\.log"')
LICENSE_MARKERS = [b"Datenlizenz Deutschland", b"www.govdata.de/dl-de/by-2-0", b"Bundesamt f"]
POS_RE = re.compile(rb"^\d+;[^;]*;(\d{3})\xb0?';.*; (\d{6}) \d{6};serial#1\([AB]\)\[[123]\]\r?$", re.M)


def main() -> None:
    dl = Path(sys.argv[1])
    pins = {}
    for i, line in enumerate(Path(sys.argv[2]).read_text(encoding="utf-8").splitlines()):
        if i and line:
            f = line.split("\t")
            pins[f[0]] = int(f[1])
    if len(pins) != 351:
        raise SystemExit(f"expected 351 pinned days, have {len(pins)}")

    feeds = sorted((dl / "feeds").glob("*.xml"))
    if len(feeds) != 13:
        raise SystemExit(f"expected 13 feeds (series + 12 monthly), found {len(feeds)}")
    series_days = set()
    monthly_days = set()
    for fp in feeds:
        raw = fp.read_bytes()
        rights = re.search(rb"<rights>(.*?)</rights>", raw, re.S)
        if not rights or not all(m in rights.group(1) for m in LICENSE_MARKERS):
            raise SystemExit(f"{fp.name}: <rights> no longer states dl-de/by-2-0 with BSH attribution")
        days = {f"{a.decode()}-{b.decode()}-{c.decode()}" for a, b, c in HREF_RE.findall(raw)}
        (series_days if fp.name == "series.xml" else monthly_days).update(days)
    for name, days in (("series feed", series_days), ("monthly feeds", monthly_days)):
        missing = sorted(set(pins) - days)
        extra = sorted(days - set(pins))
        if missing:
            raise SystemExit(f"{name} no longer lists pinned days {missing[:10]}")
        if extra:
            raise SystemExit(f"{name} lists unpinned days {extra[:10]}; refresh scripts/pinned_files.tsv")
    print(f"feeds ok: {len(feeds)} feeds, {len(series_days)} days, license present")

    inv = ["day\tsize_bytes\tsha256"]
    total = 0
    for day in sorted(pins):
        fp = dl / "logs" / f"wedel_{day}.log"
        raw = fp.read_bytes()
        if len(raw) != pins[day]:
            raise SystemExit(f"{fp.name}: {len(raw)} bytes, pinned {pins[day]}")
        if not re.match(rb"\d{1,9};", raw):
            raise SystemExit(f"{fp.name}: does not start with an AIS log line (HTML error page?)")
        hits = POS_RE.findall(raw)
        if len(hits) < 100:
            raise SystemExit(f"{fp.name}: only {len(hits)} position-report lines")
        yymmdd = (day[2:4] + day[5:7] + day[8:10]).encode()
        bad = sum(1 for _, d in hits if d != yymmdd)
        if bad > 0.01 * len(hits):
            raise SystemExit(f"{fp.name}: {bad} of {len(hits)} reports carry another date")
        if max(int(v) for v, _ in hits) > 255:
            raise SystemExit(f"{fp.name}: ROT value above 255")
        inv.append(f"{day}\t{len(raw)}\t{hashlib.sha256(raw).hexdigest()}")
        total += len(raw)
    (dl / "download_inventory.tsv").write_text("\n".join(inv) + "\n", encoding="utf-8")
    print(f"logs ok: {len(pins)} files, {total} bytes")


if __name__ == "__main__":
    main()
