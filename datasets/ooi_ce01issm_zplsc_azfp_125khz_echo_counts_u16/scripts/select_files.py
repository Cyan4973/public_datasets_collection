#!/usr/bin/env python3
"""Deterministic hourly-file selection for the CE01ISSM ZPLSC-C (AZFP) recipe.

Usage: select_files.py DEPLOYMENTS_TSV LISTING_DIR N_TARGET > selection.tsv

LISTING_DIR holds the Apache month listings saved as
  <deployment>.<data_dir>.<YYYYMM>.html
(fetched by discover.sh from
 https://rawdata.oceanobservatories.org/files/CE01ISSM/<deployment>/instrmts/dcl37/<data_dir>/DATA/<YYYYMM>/).

Rule:
  * only deployments with eligible=yes or eligible=grid_only in
    deployments.tsv (one setting key); grid_only deployments keep their days
    in the evenly spaced day grid (so the other deployments' selections are
    unchanged) but their selected rows are dropped from the output (used for
    R00018, whose 125 kHz channel sits at the noise floor);
  * only files named YYMMDDHH.01A whose listed size is "4.9M" (complete hourly
    files; exact size 5,117,760 is pinned by discover.sh HEAD requests);
  * eligible calendar days per deployment: from max(start day, first file day)
    + 2 days to min(stop day, last file day) - 2 days, inclusive (drops the
    deck/in-air days around deployment and recovery and early instrument
    stops);
  * all eligible (day, deployment) pairs are ordered by day then deployment;
    target k (0..N-1) takes day index floor((k + 0.5) * D / N) and target hour
    (7 * k + 2) mod 24 (7 is coprime with 24, so every 24 consecutive targets
    cover all hours); if that hour's file is absent, the nearest available
    hour of the same day is used (ties go to the earlier hour).
"""
import datetime as dt
import os
import re
import sys

ROW_RE = re.compile(r'href="(\d{8}\.01A)">[^<]*</a>\s+\S+ \S+\s+(\S+)')


def main():
    dep_tsv, listing_dir, n_target = sys.argv[1], sys.argv[2], int(sys.argv[3])
    deps = []
    with open(dep_tsv) as fh:
        header = fh.readline().rstrip("\n").split("\t")
        for line in fh:
            row = dict(zip(header, line.rstrip("\n").split("\t")))
            if row["eligible"] in ("yes", "grid_only"):
                deps.append(row)
    grid_only = set()
    days = []  # (date, deployment, data_dir, {hour: (monthdir, filename)})
    for dep in deps:
        files = {}
        prefix = f"{dep['deployment']}.{dep['data_dir']}."
        lists = sorted(f for f in os.listdir(listing_dir) if f.startswith(prefix) and f.endswith(".html"))
        if not lists:
            raise SystemExit(f"no listings for {dep['deployment']}")
        for name in lists:
            monthdir = name[len(prefix):-5]
            text = open(os.path.join(listing_dir, name), encoding="utf-8", errors="replace").read()
            if "</html>" not in text.lower():
                raise SystemExit(f"truncated listing {name}")
            for fn, size in ROW_RE.findall(text):
                if size != "4.9M":
                    continue
                t = dt.datetime.strptime(fn[:8], "%y%m%d%H")
                if fn[:4] != monthdir[2:]:
                    raise SystemExit(f"file {fn} listed under {monthdir}")
                files[t] = (monthdir, fn)
        if not files:
            raise SystemExit(f"no complete files for {dep['deployment']}")
        start = dt.date.fromisoformat(dep["start_utc"][:10])
        stop = dt.date.fromisoformat(dep["stop_utc"][:10])
        first = min(files).date()
        last = max(files).date()
        lo = max(start, first) + dt.timedelta(days=2)
        hi = min(stop, last) - dt.timedelta(days=2)
        byday = {}
        for t, v in files.items():
            if lo <= t.date() <= hi:
                byday.setdefault(t.date(), {})[t.hour] = v
        for d in sorted(byday):
            days.append((d, dep["deployment"], dep["data_dir"], dep["serial"], byday[d]))
        if dep["eligible"] == "grid_only":
            grid_only.add(dep["deployment"])
        print(f"{dep['deployment']} eligible_days={len(byday)} window={lo}..{hi}", file=sys.stderr)
    days.sort(key=lambda x: (x[0], x[1]))
    n_days = len(days)
    if n_days < n_target:
        raise SystemExit(f"only {n_days} eligible days")
    seen = set()
    print("deployment\tserial\tdata_dir\tmonthdir\tfilename")
    for k in range(n_target):
        d, depid, data_dir, serial, hours = days[(2 * k + 1) * n_days // (2 * n_target)]
        target = (7 * k + 2) % 24
        hour = min(hours, key=lambda h: (abs(h - target), h))
        monthdir, fn = hours[hour]
        key = (depid, fn)
        if key in seen:
            raise SystemExit(f"duplicate selection {key}")
        seen.add(key)
        if depid in grid_only:
            continue
        print(f"{depid}\t{serial}\t{data_dir}\t{monthdir}\t{fn}")


if __name__ == "__main__":
    main()
