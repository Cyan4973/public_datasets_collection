#!/usr/bin/env python3
"""Resolve the byte ranges of selected 30-minute UTC clock windows inside the five
CacheLib storage/202312 daily block-trace CSVs, using only small curl range
GETs (64 KiB each). The CSVs are sorted by op_time (epoch seconds), so the
first row of a window is found by bisection on byte offsets.

Output (stdout): TSV  file  window_utc  t_start  t_end  start_byte  end_byte  etag
where [start_byte, end_byte) holds exactly the rows with
t_start <= op_time < t_end. This table is scripts/windows.tsv; download.sh
fetches those ranges (with 512 guard bytes before and 11 after) under
If-Match on the pinned ETag.

Run from a scratch directory:
  python3 -I discover.py 0,2,4,6,8,10,12,14,16,18,20,22 1800 > windows.tsv
(window start hours of each UTC day, window length in seconds)
"""
import concurrent.futures
import subprocess
import sys

BASE = "https://cachelib-workload-sharing.s3.amazonaws.com/pub/storage/202312/"
FILES = {  # name: (size, etag, UTC day start epoch)
    "block_traces_1.csv": (1554951754, "cf230753267fef0da1e97ecec3969166-186", 1702512000),
    "block_traces_2.csv": (1582248138, "abfa35705081097a8242462005c24705-189", 1702598400),
    "block_traces_3.csv": (1642608809, "4a1dd4f155fe0cc12bad9330272b9d98-196", 1702684800),
    "block_traces_4.csv": (1666220443, "13093a64b832fa1c42ad3fea9452bc95-199", 1702771200),
    "block_traces_5.csv": (1709693765, "b80bc70b405adfbd2dec1e53300c143b-204", 1702857600),
}
HOURS = [int(h) for h in (sys.argv[1] if len(sys.argv) > 1 else "0,2,4,6,8,10,12,14,16,18,20,22").split(",")]
SPAN = int(sys.argv[2]) if len(sys.argv) > 2 else 1800
CHUNK = 65536


def fetch(name, etag, start, length):
    cmd = ["curl", "-sS", "-f", "--retry", "5", "--max-time", "60",
           "-H", f'If-Match: "{etag}"', "-r", f"{start}-{start + length - 1}", BASE + name]
    return subprocess.run(cmd, check=True, capture_output=True).stdout


def lines_after(data, base):
    """(offset, op_time) for every complete line starting after data[0]."""
    out = []
    pos = data.find(b"\n")
    while pos != -1:
        nxt = data.find(b"\n", pos + 1)
        if nxt == -1:
            break
        tok = data[pos + 1:data.find(b",", pos + 1)]
        if tok.isdigit():
            out.append((base + pos + 1, int(tok)))
        pos = nxt
    return out


def boundary(name, size, etag, target):
    """Byte offset of the first row with op_time >= target."""
    lo, hi = 0, size  # time at lo < target <= time at hi (by construction)
    while hi - lo > CHUNK // 2:
        mid = (lo + hi) // 2
        rows = lines_after(fetch(name, etag, mid, 4096), mid)
        if not rows:
            raise SystemExit(f"no row near {name}@{mid}")
        if rows[0][1] < target:
            lo = mid
        else:
            hi = mid
    data = fetch(name, etag, max(0, lo - 1), min(size, hi + 4096) - max(0, lo - 1))
    rows = lines_after(data, max(0, lo - 1))
    prev = None
    for off, t in rows:
        if t >= target:
            if prev is None or prev >= target:
                raise SystemExit(f"boundary ambiguous {name} {target}")
            return off
        prev = t
    raise SystemExit(f"boundary not found {name} {target}")


def main():
    jobs = {}
    with concurrent.futures.ThreadPoolExecutor(8) as pool:
        for name, (size, etag, day0) in FILES.items():
            for h in HOURS:
                for t in (day0 + 3600 * h, day0 + 3600 * h + SPAN):
                    if (name, t) not in jobs:
                        jobs[(name, t)] = pool.submit(boundary, name, size, etag, t)
    print("file\twindow_utc\tt_start\tt_end\tstart_byte\tend_byte\tetag")
    for name, (size, etag, day0) in FILES.items():
        for h in HOURS:
            t = day0 + 3600 * h
            s = jobs[(name, t)].result()
            e = jobs[(name, t + SPAN)].result()
            print(f"{name}\t{h:02d}00\t{t}\t{t + SPAN}\t{s}\t{e}\t{etag}")


if __name__ == "__main__":
    main()
