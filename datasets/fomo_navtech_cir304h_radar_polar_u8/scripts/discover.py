#!/usr/bin/env python3
"""Resolve the pinned FoMo Navtech scan selection (documentation tool).

This is how scripts/fomo_pins.py was produced on 2026-11-30. It is NOT run by
download.sh, which only fetches the pinned keys. All network I/O goes through
the curl CLI (anonymous S3 REST, bucket fomo-dataset, us-west-2).

For every trajectory listed in the bucket's sizes.json:
  1. t_first = first key under <seq>/navtech/ (ListObjectsV2, max-keys=1)
  2. t_last  = last key, found by bisecting the timestamp with start-after
     (keys are 16-digit microsecond timestamps, so lexicographic == numeric)
  3. for each fraction f in FRACTIONS, pick the first key whose timestamp is
     >= t_first + f * (t_last - t_first); record key, size and ETag
  4. range-GET the first 33 bytes of each pick and check the PNG signature
     and IHDR (6859 x 400, depth 8, colour type 0, interlace 0)

Usage: discover.py <workdir>   (writes <workdir>/fomo_pins_generated.py)
"""
import json
import re
import struct
import subprocess
import sys
from pathlib import Path

BUCKET = "https://fomo-dataset.s3.amazonaws.com"
FRACTIONS = ((1, 3), (2, 3))
KEY_RE = re.compile(r"<Key>([^<]*)</Key>")
CONTENTS_RE = re.compile(
    r"<Contents><Key>([^<]*)</Key><LastModified>[^<]*</LastModified>"
    r"<ETag>&quot;([0-9a-f]{32})&quot;</ETag>.*?<Size>(\d+)</Size>", re.S)


def curl(url, extra=()):
    out = subprocess.run(
        ["curl", "-fsS", "--retry", "5", "--max-time", "60", *extra, url],
        check=True, capture_output=True)
    return out.stdout


def first_after(prefix, start_after=None):
    url = f"{BUCKET}/?list-type=2&max-keys=1&prefix={prefix}"
    if start_after:
        url += f"&start-after={start_after}"
    body = curl(url).decode()
    m = CONTENTS_RE.search(body)
    if not m:
        return None
    return m.group(1), m.group(2), int(m.group(3))


def ts_of(key):
    stem = key.rsplit("/", 1)[1]
    if not re.fullmatch(r"\d{16}\.png", stem):
        raise SystemExit(f"unexpected navtech key {key}")
    return int(stem[:-4])


def main():
    work = Path(sys.argv[1])
    work.mkdir(parents=True, exist_ok=True)
    sizes = json.loads(curl(f"{BUCKET}/sizes.json"))
    picks = []
    for dep in sorted(sizes):
        for traj in sorted(sizes[dep]):
            prefix = f"data/{dep}/{traj}/navtech/"
            first = first_after(prefix)
            if first is None:
                print(f"skip {prefix}: no navtech keys", flush=True)
                continue
            t0 = ts_of(first[0])
            lo, hi = t0, t0 + 4 * 3600 * 1_000_000
            if first_after(prefix, f"{prefix}{hi:016d}") is not None:
                raise SystemExit(f"{prefix} longer than 4 h")
            while hi - lo > 200_000:  # 0.2 s, below the 0.25 s scan period
                mid = (lo + hi) // 2
                if first_after(prefix, f"{prefix}{mid:016d}") is None:
                    hi = mid
                else:
                    lo = mid
            last = first_after(prefix, f"{prefix}{lo:016d}")
            t1 = ts_of(last[0])
            for num, den in FRACTIONS:
                target = t0 + (t1 - t0) * num // den
                key, etag, size = first_after(prefix, f"{prefix}{target:016d}")
                head = curl(f"{BUCKET}/{key}", ["-r", "0-32"])
                if head[:8] != b"\x89PNG\r\n\x1a\n" or head[12:16] != b"IHDR":
                    raise SystemExit(f"{key}: not a PNG")
                w, h, depth, ctype, comp, filt, inter = struct.unpack(">IIBBBBB", head[16:29])
                geom = (w, h, depth, ctype, comp, filt, inter)
                picks.append((dep, traj, f"{num}/{den}", key, size, etag, geom, t0, t1))
                print(dep, traj, f"{num}/{den}", key.rsplit('/', 1)[1], size, etag, geom,
                      f"span_s={(t1 - t0) / 1e6:.1f}", flush=True)
    with open(work / "fomo_pins_generated.py", "w") as f:
        f.write("SCANS = [\n")
        for dep, traj, frac, key, size, etag, geom, t0, t1 in picks:
            f.write(f"    ({key!r}, {size}, {etag!r}),  # {frac} {geom} "
                    f"first={t0} last={t1}\n")
        f.write("]\n")
    print(f"picks={len(picks)}")


if __name__ == "__main__":
    main()
