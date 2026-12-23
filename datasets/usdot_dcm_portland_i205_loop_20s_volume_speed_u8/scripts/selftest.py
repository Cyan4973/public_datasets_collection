#!/usr/bin/env python3
"""Self-test of the parsers on synthetic input (no network, no real data).

Usage: selftest.py <scratch_dir>

1. build.parse_ts/local_day/day_label agree with datetime + zoneinfo
   America/Los_Angeles on every 20-s stamp of the period (2011-11-06 must have
   4,500 intervals, every other day 4,320).
2. A synthetic gzip CSV in the SODA layout (status 0 fills, status 2/3 rows,
   empty cells, speed 0) is accepted by dlcheck's row checks except the row
   count, and build.read_detector keeps exactly the status-2 values.
"""
import datetime as dt
import gzip
import os
import subprocess
import sys
from collections import Counter

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import build  # noqa: E402
import pins  # noqa: E402


def fail(msg):
    print("SELFTEST FAIL: " + msg, file=sys.stderr)
    sys.exit(1)


def stamp(t):
    return t.strftime("%Y-%m-%dT%H:%M:%S.000Z")


def main():
    scratch = sys.argv[1]
    os.makedirs(scratch, exist_ok=True)
    from zoneinfo import ZoneInfo
    la = ZoneInfo("America/Los_Angeles")
    t = dt.datetime(2011, 9, 15, 7, 0, 0, tzinfo=dt.timezone.utc)
    end = dt.datetime(2011, 11, 15, 7, 59, 40, tzinfo=dt.timezone.utc)
    per_day = Counter()
    n = 0
    while t <= end:
        s = stamp(t)
        secs = build.parse_ts(s)
        if secs != int((t - dt.datetime(2011, 9, 15, tzinfo=dt.timezone.utc)).total_seconds()):
            fail("parse_ts %s" % s)
        di = build.local_day(secs)
        if build.day_label(di) != t.astimezone(la).strftime("%Y%m%d"):
            fail("local day %s: %s vs %s" % (s, build.day_label(di), t.astimezone(la)))
        per_day[build.day_label(di)] += 1
        t += dt.timedelta(seconds=20)
        n += 1
    if len(per_day) != pins.LOCAL_DAYS:
        fail("days %d" % len(per_day))
    for d, c in per_day.items():
        want = 4500 if d == "20111106" else 4320
        if c != want:
            fail("day %s has %d stamps, want %d" % (d, c, want))
    print("selftest: %d stamps, %d local days, DST day 4500 ok" % (n, len(per_day)))

    # Synthetic export: two local days around the DST end, plus edge rows.
    rows = []
    base = dt.datetime(2011, 11, 6, 8, 59, 0, tzinfo=dt.timezone.utc)   # 01:59 PDT
    pattern = [("3", "40", "2"), ("0", "", "0"), ("", "", "0"), ("5", "0", "2"),
               ("1", "94", "3"), ("12", "55", "2"), ("7", "", "2"), ("", "61", "2")]
    for i in range(16):
        tt = base + dt.timedelta(seconds=20 * i)
        v, sp, st = pattern[i % len(pattern)]
        rows.append((tt, v, sp, st))
    path = os.path.join(scratch, "det_9999.csv.gz")
    with gzip.open(path, "wt", encoding="ascii", newline="") as f:
        f.write(pins.HEADER_LINE + "\n")
        for tt, v, sp, st in rows:
            q = lambda x: ('"%s"' % x) if x != "" else ""  # noqa: E731
            f.write('"9999","%s",%s,%s,"%s"\n' % (stamp(tt), q(v), q(sp), st))
    days = build.read_detector(path)
    want_vol, want_spd, want_days = Counter(), Counter(), Counter()
    for tt, v, sp, st in rows:
        lab = tt.astimezone(la).strftime("%Y%m%d")
        want_days[lab] += 1
        if st == "2":
            if v != "":
                want_vol[lab] += 1
            if sp != "" and int(sp) > 0:
                want_spd[lab] += 1
    got_days = {build.day_label(k): v["rows"] for k, v in days.items()}
    if got_days != dict(want_days):
        fail("day split %r vs %r" % (got_days, dict(want_days)))
    for k, rec in days.items():
        lab = build.day_label(k)
        if len(rec["vol"]) != want_vol[lab] or len(rec["spd"]) != want_spd[lab]:
            fail("kept counts on %s: %d/%d vs %d/%d" % (lab, len(rec["vol"]), len(rec["spd"]), want_vol[lab], want_spd[lab]))
        if 0 in rec["spd"]:
            fail("speed 0 kept")
    # dlcheck must reject this file for its row count (and only for that).
    r = subprocess.run([sys.executable, "-B", "-I", os.path.join(HERE, "dlcheck.py"), "csv", path, "9999"],
                       capture_output=True, text=True)
    if r.returncode == 0 or "rows, pinned" not in r.stderr:
        fail("dlcheck did not reject the short file for its row count: %r" % r.stderr)
    # and must reject a malformed value
    bad = os.path.join(scratch, "det_9998.csv.gz")
    with gzip.open(bad, "wt", encoding="ascii", newline="") as f:
        f.write(pins.HEADER_LINE + "\n")
        f.write('"9998","2011-09-15T07:00:00.000Z","x","","2"\n')
    r = subprocess.run([sys.executable, "-B", "-I", os.path.join(HERE, "dlcheck.py"), "csv", bad, "9998"],
                       capture_output=True, text=True)
    if r.returncode == 0 or "non-integer volume" not in r.stderr:
        fail("dlcheck accepted a malformed volume: %r" % r.stderr)
    print("selftest: synthetic export split/keep rules ok; dlcheck truncation/malformed rejection ok")


if __name__ == "__main__":
    main()
