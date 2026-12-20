#!/usr/bin/env python3
"""Authoring-only resolver for sources.tsv (run via discover.sh; download.sh does not need it).

Selection rule (pinned; see README.md):

* 120 target days evenly spaced from 2021-03-01 to 2026-05-31 (UTC), the span in
  which GOLD Channel A runs dayside disk scans (CHA was off or empty from
  2018-10 to early 2021 while Channel B carried the scans; the HelioCloud
  level1a tree ends at 2026 DOY 153).
* For each target day, list every ``GOLD_L1A_CHA_YYYY_DDD_HH_MM_vVV_rRR.nc`` key
  with S3 ListObjectsV2 (curl), keep the highest version/revision per minute,
  and find "scan runs": maximal runs of consecutive minutes whose file is
  larger than 2,000,000 bytes, at least 8 minutes long, starting between
  10:00 and 18:59 UT.  Dayside disk scans (in-file Obs_Type 1, slit 6,
  scanning mirror) are exactly such runs; night scans, idle and dark minutes
  are 0.2-1.5 MB.
* Pick run number ``i mod len(runs)`` for the i-th target day (rotates the UT
  hour / scanned hemisphere) and take its middle minute.  If a day has no run,
  try the next day (up to 7 days later).
* build.py later keeps a pinned minute only if every packet in it has
  Obs_Type == 1 and Slit_Position == 6 (and Channel_ID == 0); the run
  heuristic is only a pre-filter.

Output columns: filename, key, size_bytes, md5_etag, target_day, day, run_start,
run_len, run_index, n_runs.
"""
from __future__ import annotations

import argparse
import datetime as dt
import re
import subprocess
import sys
import urllib.parse

BUCKET = "https://gov-nasa-hdrl-data1.s3.amazonaws.com/"
PREFIX = "spdf/cdaweb/data/gold/level1a/"
START = dt.date(2021, 3, 1)
END = dt.date(2026, 5, 31)
N_DAYS = 120
SIZE_THRESHOLD = 2_000_000
MIN_RUN = 8
RUN_START_MIN = 10 * 60
RUN_START_MAX = 18 * 60 + 59
KEY_RE = re.compile(r"GOLD_L1A_CHA_(\d{4})_(\d{3})_(\d{2})_(\d{2})_v(\d{2})_r(\d{2})\.nc$")


def list_prefix(prefix: str) -> list[tuple[str, int, str]]:
    out = []
    token = None
    while True:
        query = {"list-type": "2", "prefix": prefix}
        if token:
            query["continuation-token"] = token
        xml = subprocess.run(
            ["curl", "--fail", "--silent", "--show-error", "--retry", "5", "--retry-delay", "3",
             "--max-time", "120", BUCKET + "?" + urllib.parse.urlencode(query)],
            capture_output=True, text=True, check=True).stdout
        for block in re.findall(r"<Contents>(.*?)</Contents>", xml, flags=re.S):
            key = re.search(r"<Key>([^<]+)</Key>", block).group(1)
            size = int(re.search(r"<Size>(\d+)</Size>", block).group(1))
            etag = re.search(r"<ETag>(?:&quot;|\")([^&\"]+)(?:&quot;|\")</ETag>", block).group(1)
            out.append((key, size, etag))
        match = re.search(r"<NextContinuationToken>([^<]+)</NextContinuationToken>", xml)
        if not match:
            return out
        token = match.group(1)


def day_runs(day: dt.date) -> list[list[tuple[int, str, int, str]]]:
    doy = day.timetuple().tm_yday
    keys = list_prefix(f"{PREFIX}{day.year}/{doy:03d}/")
    best: dict[int, tuple[tuple[int, int], str, int, str]] = {}
    for key, size, etag in keys:
        m = KEY_RE.search(key)
        if not m:
            continue
        if (int(m.group(1)), int(m.group(2))) != (day.year, doy):
            raise SystemExit(f"key outside its day prefix: {key}")
        minute = int(m.group(3)) * 60 + int(m.group(4))
        ver = (int(m.group(5)), int(m.group(6)))
        if minute not in best or ver > best[minute][0]:
            best[minute] = (ver, key, size, etag)
    runs: list[list[tuple[int, str, int, str]]] = []
    cur: list[tuple[int, str, int, str]] = []
    for minute in sorted(best):
        _ver, key, size, etag = best[minute]
        if size > SIZE_THRESHOLD and cur and minute == cur[-1][0] + 1:
            cur.append((minute, key, size, etag))
            continue
        if len(cur) >= MIN_RUN:
            runs.append(cur)
        cur = [(minute, key, size, etag)] if size > SIZE_THRESHOLD else []
    if len(cur) >= MIN_RUN:
        runs.append(cur)
    return [r for r in runs if RUN_START_MIN <= r[0][0] <= RUN_START_MAX]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    args = ap.parse_args()
    span = (END - START).days
    rows = []
    for i in range(N_DAYS):
        target = START + dt.timedelta(days=round(i * span / (N_DAYS - 1)))
        for shift in range(8):
            day = target + dt.timedelta(days=shift)
            runs = day_runs(day)
            if runs:
                break
        else:
            print(f"no scan run near {target}", file=sys.stderr)
            continue
        idx = i % len(runs)
        run = runs[idx]
        minute, key, size, etag = run[len(run) // 2]
        if not re.fullmatch(r"[0-9a-f]{32}", etag):
            raise SystemExit(f"multipart or malformed ETag for {key}: {etag}")
        rows.append((key.rsplit("/", 1)[1], key, size, etag, target.isoformat(), day.isoformat(),
                     f"{run[0][0] // 60:02d}:{run[0][0] % 60:02d}", len(run), idx, len(runs)))
        print(f"{i:3d} {day} runs={len(runs)} pick={key.rsplit('/', 1)[1]} size={size}", file=sys.stderr)
    with open(args.out, "w", encoding="utf-8") as fh:
        fh.write("filename\tkey\tsize_bytes\tmd5_etag\ttarget_day\tday\trun_start\trun_len\trun_index\tn_runs\n")
        for row in rows:
            fh.write("\t".join(str(v) for v in row) + "\n")
    print(f"rows={len(rows)} bytes={sum(r[2] for r in rows)}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
