#!/usr/bin/env python3
"""Semantic validation of one range-fetched nested FPPMW member (download.sh).

Fully stream-inflates both zip layers (CRC32 + size of the daily zip and of the
CSV), then checks the AEMO C/I/D structure: the C header names the expected
report (NEXT_DAY_FPPMW for h1, NEXT_DAY_FPPMW_2 for h2), the I,FPP,UNIT_MW
header carries the needed columns, the D rows are FPP,UNIT_MW records whose
MEASUREMENT_DATETIME falls in the expected half-trading-day window, and the
report ends with the C,"END OF REPORT" trailer.
"""
from __future__ import annotations

import datetime as dt
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import fpp_stream  # noqa: E402

NEEDED = ["MEASUREMENT_DATETIME", "FPP_UNITID", "VERSIONNO", "MEASURED_MW", "MW_QUALITY_FLAG"]


def window(file_date: str, half: str):
    day = dt.datetime.strptime(file_date, "%Y%m%d") - dt.timedelta(days=1)
    start = day + dt.timedelta(hours=4 if half == "h1" else 16, seconds=4)
    return start, start + dt.timedelta(hours=12, seconds=-4)


def main() -> int:
    path, member, crc, inner_size, file_date, half = sys.argv[1:7]
    report = "NEXT_DAY_FPPMW" if half == "h1" else "NEXT_DAY_FPPMW_2"
    w0, w1 = window(file_date, half)
    info: dict = {}
    hdr = None
    n_d = 0
    first = last = None
    trailer = None
    units = set()
    lines = fpp_stream.iter_lines(
        fpp_stream.iter_csv_chunks(path, member, int(crc, 16), int(inner_size), info))
    total = 0
    for i, line in enumerate(lines):
        total = i + 1
        if i == 0:
            f = line.decode().split(",")
            if f[0] != "C" or f[2] != report:
                raise SystemExit(f"unexpected C header: {line[:120]!r}")
            continue
        if line.startswith(b"D,"):
            if hdr is None:
                raise SystemExit("D row before I header")
            n_d += 1
            if n_d <= 2000 or n_d % 50000 == 0:
                f = line.split(b",")
                if len(f) != len(hdr) or f[1] != b"FPP" or f[2] != b"UNIT_MW":
                    raise SystemExit(f"malformed D row: {line[:160]!r}")
                ts = f[hdr["MEASUREMENT_DATETIME"]].strip(b'"').decode()
                t = dt.datetime.strptime(ts, "%Y/%m/%d %H:%M:%S")
                if not (w0 <= t <= w1):
                    raise SystemExit(f"measurement {ts} outside window {w0}..{w1}")
                first = first or t
                last = t
                units.add(f[hdr["FPP_UNITID"]])
        elif line.startswith(b"I,"):
            f = line.decode().split(",")
            if f[1:3] != ["FPP", "UNIT_MW"] or hdr is not None:
                raise SystemExit(f"unexpected I header: {line[:160]!r}")
            hdr = {h: k for k, h in enumerate(f)}
            missing = [c for c in NEEDED if c not in hdr]
            if missing:
                raise SystemExit(f"I header lacks {missing}")
        elif line.startswith(b"C,"):
            trailer = line
    if trailer is None or b"END OF REPORT" not in trailer:
        raise SystemExit("missing END OF REPORT trailer")
    if trailer.split(b",")[-1].strip() != str(total).encode():
        raise SystemExit(f"trailer {trailer!r} != line count {total}")
    if n_d < 1_000_000:
        raise SystemExit(f"only {n_d} D rows")
    print(f"ok member={member} csv={info['csv_member']} csv_bytes={info['csv_size']} "
          f"d_rows={n_d} first={first} last_sampled={last} units_sampled={len(units)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
