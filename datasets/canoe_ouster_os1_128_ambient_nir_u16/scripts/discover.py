#!/usr/bin/env python3
"""Resolve the pinned CANOE Ouster OS1-128 lidar scan list (documentation / re-pin tool).

Not run by download.sh: the pinned list lives in scripts/pins.tsv. This script
records how that list was produced, using anonymous S3 ListObjectsV2 calls via
curl (never urllib):

  1. sequences = CommonPrefixes of the bucket root (canoe-YYYY-MM-DD-HH-MM/)
  2. per sequence, first scan = first key under <seq>/lidar/ (max-keys=1);
     last scan = binary search on start-after=<seq>/lidar/<microseconds>
     at 1 ms resolution
  3. n = min(N, floor(span / 10 s)) target times evenly spaced over
     [first, last] at the centres of n equal bins; each target resolves to the
     first key strictly after <seq>/lidar/<target> (start-after, max-keys=1);
     a resolved scan closer than 10 s to the previously kept one (possible
     only across a recording gap) is dropped, so kept scans are >= 10 s apart
  4. keys, sizes and MD5 ETags (single-part uploads) are written to the TSV

Usage: discover.py OUT_TSV [scans_per_sequence]
"""
from __future__ import annotations

import re
import subprocess
import sys
import urllib.parse

BUCKET = "https://canoe-data.s3.us-west-2.amazonaws.com/"
MIN_GAP_US = 10 * 10**6
KEY_RE = re.compile(r"^(canoe-\d{4}-\d{2}-\d{2}-\d{2}-\d{2})/lidar/(\d{16})\.bin$")


def s3_list(params: dict) -> str:
    url = BUCKET + "?" + urllib.parse.urlencode(params)
    r = subprocess.run(["curl", "-fsS", "--retry", "5", "--retry-delay", "3", "--max-time", "120", url],
                       capture_output=True, text=True, check=True)
    return r.stdout


def first_after(seq: str, start_after: str | None):
    p = {"list-type": "2", "max-keys": "1", "prefix": f"{seq}lidar/"}
    if start_after is not None:
        p["start-after"] = start_after
    d = s3_list(p)
    m = re.search(r"<Contents>(.*?)</Contents>", d, re.S)
    if not m:
        return None
    c = m.group(1)
    key = re.search(r"<Key>(.*?)</Key>", c).group(1)
    size = int(re.search(r"<Size>(\d+)</Size>", c).group(1))
    etag = re.search(r"<ETag>(.*?)</ETag>", c).group(1).replace("&quot;", "").strip('"')
    return key, size, etag


def ts_of(key: str) -> int:
    m = KEY_RE.match(key)
    if not m:
        raise SystemExit(f"unexpected key {key}")
    return int(m.group(2))


def main() -> None:
    out = sys.argv[1]
    n = int(sys.argv[2]) if len(sys.argv) > 2 else 60
    seqs = re.findall(r"<Prefix>(canoe-[^<]*/)</Prefix>", s3_list({"list-type": "2", "delimiter": "/"}))
    rows = []
    for seq in seqs:
        first = first_after(seq, None)
        if first is None:
            print(f"{seq} has no lidar/ scans; skipped", file=sys.stderr)
            continue
        t0 = ts_of(first[0])
        lo, hi = t0, t0 + 3 * 86400 * 10**6  # last scan timestamp lies in [lo, hi)
        while hi - lo > 1000:
            mid = (lo + hi) // 2
            if first_after(seq, f"{seq}lidar/{mid:016d}") is None:
                hi = mid
            else:
                lo = mid
        last = first_after(seq, f"{seq}lidar/{lo:016d}")
        t1 = ts_of(last[0]) if last else lo
        span = t1 - t0
        nseq = min(n, span // MIN_GAP_US)
        picked = []
        for i in range(nseq):
            target = t0 + (2 * i + 1) * span // (2 * nseq)
            got = first_after(seq, f"{seq}lidar/{target:016d}")
            if got and (not picked or ts_of(got[0]) - ts_of(picked[-1][0]) >= MIN_GAP_US):
                picked.append(got)
        print(f"{seq} first={t0} last={t1} span_s={span / 1e6:.1f} picked={len(picked)}", file=sys.stderr)
        for key, size, etag in picked:
            rows.append((seq.rstrip("/"), key, size, etag))
    with open(out, "w") as f:
        f.write("sequence\tkey\tsize_bytes\tmd5\n")
        for r in rows:
            f.write("\t".join(map(str, r)) + "\n")
    print(f"wrote {len(rows)} rows to {out}", file=sys.stderr)


if __name__ == "__main__":
    main()
