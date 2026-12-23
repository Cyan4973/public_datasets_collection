#!/usr/bin/env python3
"""Resolve the pinned CDSN station-day plan (documents how plan.tsv was
produced; build/verify never run this).

Epochs (`epochs()`): from the FDSN station-service channel text for network
CD, keep the LHZ (blank location, 1 sps) epochs whose SensorDescription is
exactly 'Streckeisen STS-1V Seismometer' (scale frequency 0.04 Hz, units M).
This keeps BJI, ENH, HIA, KMI, LSA, MDJ (three epochs), QIZ, SSE and WMQ and
drops the BJI 1993-06-09..1994-04-15 'Streckeisen STS-1V/VBB Seismometer'
epoch (different response: scale 4.0265E9 at 0.02 Hz, units M/S) and LZH,
whose LHZ is a 'Geotech KS-36000 Borehole Seismometer'. Candidate days lie
strictly inside an epoch (first full day after its start .. last full day
before its end).

Plan (`plan`): for every kept station, split the union of its kept epochs'
candidate days into STRATA equal strata and pick one day per stratum at
crc32(station:k) offset, so every station contributes the same number of days
spread evenly over its whole STS-1V epoch. No presence probe is made: the
FDSN availability service is retired (HTTP 404) and EarthScope dataselect
takes ~2.5 s per request whatever its size, so a 10-minute presence probe
costs as much time as fetching the whole day (~180 KB). download.sh fetches
every plan day (HTTP 404 = no data) and build.sh keeps the station-days that
are complete and pass the content policy.
"""
from __future__ import annotations

import argparse
import datetime as dt
import sys
import zlib
from pathlib import Path

NET, LOC, CHA = "CD", "", "LHZ"
SENSOR = "Streckeisen STS-1V Seismometer"
SCALE_FREQ = 0.04
SCALE_UNITS = "M"
RATE = 1.0
STRATA = 128


def epochs(inventory: Path):
    """station -> sorted list of (first_full_day, last_full_day) kept epochs."""
    text = inventory.read_text()
    if not text.startswith("#Network | Station | Location | Channel"):
        raise SystemExit("station inventory is not FDSN text")
    out = {}
    for line in text.splitlines():
        if line.startswith("#") or not line.strip():
            continue
        f = [x.strip() for x in line.split("|")]
        if f[0] != NET or f[2] != LOC or f[3] != CHA or f[10] != SENSOR:
            continue
        if float(f[12]) != SCALE_FREQ or f[13] != SCALE_UNITS or float(f[14]) != RATE:
            continue
        s = dt.date.fromisoformat(f[15][:10]) + dt.timedelta(days=1)
        e = dt.date.fromisoformat(f[16][:10]) - dt.timedelta(days=1)
        if e >= s:
            out.setdefault(f[1], []).append((s, e))
    return {k: sorted(v) for k, v in sorted(out.items())}


def candidates(inventory: Path):
    """(station, day) candidates, one per stratum, in time order per station."""
    out = []
    for sta, eps in epochs(inventory).items():
        days = []
        for s, e in eps:
            days.extend(s + dt.timedelta(days=i) for i in range((e - s).days + 1))
        days = sorted(set(days))
        n = len(days)
        for k in range(STRATA):
            lo, hi = k * n // STRATA, (k + 1) * n // STRATA
            if hi <= lo:
                continue
            out.append((sta, days[lo + zlib.crc32(f"{sta}:{k}".encode()) % (hi - lo)]))
    return out


def cmd_plan(a):
    cands = candidates(Path(a.inventory))
    with open(a.out, "w") as fh:
        fh.write("station\tday\n")
        for sta, d in cands:
            fh.write(f"{sta}\t{d}\n")
    for sta in sorted({s for s, _ in cands}):
        ds = [d for s, d in cands if s == sta]
        print(f"{sta}: days={len(ds)} {ds[0]}..{ds[-1]}", file=sys.stderr)
    print(f"stations={len({s for s, _ in cands})} plan={len(cands)}", file=sys.stderr)


def main():
    p = argparse.ArgumentParser()
    sub = p.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("plan")
    b.add_argument("--inventory", required=True)
    b.add_argument("--out", required=True)
    a = p.parse_args()
    {"plan": cmd_plan}[a.cmd](a)


if __name__ == "__main__":
    main()
