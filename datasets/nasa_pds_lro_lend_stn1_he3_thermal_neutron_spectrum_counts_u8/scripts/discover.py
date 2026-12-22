#!/usr/bin/env python3
"""Author-time discovery for the LEND STN1 recipe (metadata/probe only).

Not run by download.sh or build.sh. It documents how sources.tsv was resolved:

1. Fetch the collection MD5 list (lrolen_0xxx_<date>.md5) with curl and take
   every data/<YYYY>/<YYYYMMDD>/lend_edr_sci_<YYYYMMDD>.dat entry.
2. For every calendar month from 2009-07 to 2015-03 (STN1 is all-zero on every
   day probed from 2015-04-15 onward), order that month's archived days by
   distance to the 15th (earlier day first on ties) and take the first day that
   passes:
     - HEAD content-length == 31,968,000 (86,400 x 370-byte rows, no short day)
     - one multipart range GET of 144 rows (every 600th row): every row starts
       with sync 7C6EA12C, LRO_TIME_SEC advances by exactly 600 s between probe
       rows (contiguous 1 s rows), STN1 counts sum > 0 on every probe row (no
       detector-off stretch visible at 10-minute resolution), values <= 255,
       mean probe rate <= 60 counts/s (quiet-time lunar albedo is 15-45
       counts/s; a solar-particle-event day such as 2012-03-14, 268 counts/s
       with probe values up to 214, is a charged-particle-dominated regime
       that would also risk overflowing uint8), and mean probe channel-1
       count <= 0.5 (repair phase: rejects the alternate STN1 instrument
       setting seen on 2010-01-15 00:00-15:47 UTC, ch1 ~5 counts/s, against
       <= 0.006 per hour on every normal day).
3. Write sources.tsv: day, rel_dir, bytes, md5 (from the list), probe stats.

Usage (from a scratch directory): python3 discover.py OUT_DIR
"""
from __future__ import annotations

import datetime as dt
import re
import struct
import subprocess
import sys
from pathlib import Path

BASE = "https://pds-geosciences.wustl.edu/lro/lro-l-lend-2-edr-v1"
MD5_NAME = "lrolen_0xxx_261214.md5"
ROW = 370
ROWS = 86400
SIZE = ROW * ROWS
SYNC = bytes.fromhex("7c6ea12c")
STEP = 600
MAX_PROBE_RATE = 60.0
MAX_PROBE_CH1 = 0.5
FIRST = (2009, 7)
LAST = (2015, 3)


def curl(args: list[str]) -> bytes:
    r = subprocess.run(["curl", "-sSfL", "--max-time", "120", "--retry", "3", *args], capture_output=True)
    if r.returncode != 0:
        raise RuntimeError(f"curl {args[-1]} rc={r.returncode} {r.stderr.decode(errors='replace')[:200]}")
    return r.stdout


def head_size(url: str) -> int:
    out = curl(["-I", url]).decode("latin-1")
    sizes = re.findall(r"(?im)^content-length:\s*(\d+)", out)
    return int(sizes[-1]) if sizes else -1


def probe_rows(url: str) -> list[bytes]:
    rows = list(range(0, ROWS, STEP))
    rng = ",".join(f"{r * ROW}-{r * ROW + ROW - 1}" for r in rows)
    body = curl(["-r", rng, url])
    out: dict[int, bytes] = {}
    pos = 0
    pat = re.compile(rb"Content-Range: bytes (\d+)-(\d+)/(\d+)\r?\n\r?\n")
    while True:
        m = pat.search(body, pos)
        if not m:
            break
        start, end, total = (int(x) for x in m.groups())
        if total != SIZE:
            raise RuntimeError(f"total {total}")
        data = body[m.end():m.end() + (end - start + 1)]
        out[start // ROW] = data
        pos = m.end() + len(data)
    return [out.get(r, b"") for r in rows]


def check_day(day: str) -> dict | None:
    url = f"{BASE}/lrolen_0xxx/data/{day[:4]}/{day}/lend_edr_sci_{day}.dat"
    size = head_size(url)
    if size != SIZE:
        return {"reject": f"size={size}"}
    rows = probe_rows(url)
    t0 = None
    tot = 0
    ch1 = 0
    mx = 0
    for i, r in enumerate(rows):
        if len(r) != ROW or r[:4] != SYNC:
            return {"reject": f"sync/len at probe {i}"}
        t = struct.unpack_from(">I", r, 12)[0]
        if t0 is None:
            t0 = t
        elif t - t0 != i * STEP:
            return {"reject": f"time gap at probe {i} ({t - t0} != {i * STEP})"}
        v = struct.unpack_from(">16H", r, 18)
        if sum(v) == 0:
            return {"reject": f"stn1 zero at probe {i}"}
        if max(v) > 255:
            return {"reject": f"stn1 >255 at probe {i}"}
        tot += sum(v)
        ch1 += v[1]
        mx = max(mx, max(v))
    rate = tot / len(rows)
    if rate > MAX_PROBE_RATE:
        return {"reject": f"probe mean {rate:.1f} cps > {MAX_PROBE_RATE} (solar-particle-event day)"}
    if ch1 / len(rows) > MAX_PROBE_CH1:
        return {"reject": f"probe mean ch1 {ch1 / len(rows):.2f} > {MAX_PROBE_CH1} (alternate instrument setting)"}
    return {"rate": rate, "max": mx, "sclk0": t0}


def main() -> int:
    out_dir = Path(sys.argv[1])
    out_dir.mkdir(parents=True, exist_ok=True)
    md5_path = out_dir / MD5_NAME
    if not md5_path.exists():
        md5_path.write_bytes(curl([f"{BASE}/{MD5_NAME}"]))
    md5 = {}
    for line in md5_path.read_text(encoding="latin-1").splitlines():
        m = re.match(r"([0-9A-Fa-f]{32})\s+lrolen_0xxx\\data\\(\d{4})\\(\d{8})\\lend_edr_sci_(\d{8})\.dat$", line.strip())
        if m:
            md5[m.group(4)] = m.group(1).lower()
    print(f"sci days in md5 list: {len(md5)}", flush=True)
    lines = ["day\trel_dir\tbytes\tmd5\tprobe_rate_cps\tprobe_max\tsclk_start"]
    y, mo = FIRST
    while (y, mo) <= LAST:
        days = sorted((d for d in md5 if d.startswith(f"{y:04d}{mo:02d}")), key=lambda d: (abs(int(d[6:]) - 15), int(d[6:])))
        chosen = None
        for d in days[:12]:
            res = check_day(d)
            print(d, res, flush=True)
            if res and "reject" not in res:
                chosen = (d, res)
                break
        if chosen:
            d, res = chosen
            lines.append(f"{d}\t{d[:4]}/{d}\t{SIZE}\t{md5[d]}\t{res['rate']:.2f}\t{res['max']}\t{res['sclk0']}")
        else:
            print(f"month {y}-{mo:02d}: no day passed", flush=True)
        mo += 1
        if mo == 13:
            y, mo = y + 1, 1
    (out_dir / "sources.tsv").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"selected {len(lines) - 1} days", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
