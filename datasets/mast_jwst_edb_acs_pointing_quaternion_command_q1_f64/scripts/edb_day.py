#!/usr/bin/env python3
"""Parse and validate one MAST JWST EDB daily CSV export of SA_ZPTQCMD1.

Shared by download.sh (validation, replacement decision) and build.py
(sample emission). verify.sh deliberately does NOT import this module; it
carries its own reader.

Export format (MAST JWST EDB API, Download/file?uri=mast:jwstedb/<MNEMONIC>-
<start>-<end>.csv):

    theTime,MJD,euvalue,sqldataType
    2022-02-15 00:00:00.412000,59625.0000047685,-0.6009965636,float
    ...

Kept-row rule: a row is kept for day D exactly when its theTime date prefix
equals D (YYYY-MM-DD). The API adds one boundary row from before the window
start (e.g. 23:59:59.x of D-1); it is dropped, so adjacent days never share a
row. Rows are kept in the returned (time) order; nothing is resampled.

Exit codes of the `check` command:
    0  valid day
    3  semantically unusable day (short/gappy, degenerate, out of range):
       download.sh replaces it by the next calendar day
    2  malformed export (wrong header, non-float type, unparsable row,
       time disorder, MJD/time mismatch): fatal
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import math
import os
import struct
import sys

HEADER = "theTime,MJD,euvalue,sqldataType"
MIN_ROWS = 80_000          # nominal full day at 1.024 s cadence = 84,375-84,377
MAX_ROWS = 200_000         # sanity bound (extra interleaved packets add ~10k)
MIN_DISTINCT = 64          # safe-mode / frozen-command guard
MJD_EPOCH = dt.datetime(1858, 11, 17)
MJD_TOL_DAYS = 2e-8        # ~1.7 ms; MJD text has 10 decimals (~8.6 us)


class Malformed(Exception):
    pass


class Unusable(Exception):
    pass


def parse_time(text: str) -> dt.datetime:
    for fmt in ("%Y-%m-%d %H:%M:%S.%f", "%Y-%m-%d %H:%M:%S"):
        try:
            return dt.datetime.strptime(text, fmt)
        except ValueError:
            pass
    raise Malformed(f"unparsable theTime {text!r}")


def parse_day(raw: bytes, day: str) -> dict:
    """Return {'values': [...], stats...}; raise Malformed or Unusable."""
    try:
        text = raw.decode("ascii")
    except UnicodeDecodeError as exc:
        raise Malformed(f"non-ASCII payload: {exc}") from None
    lines = text.split("\n")
    if lines and lines[-1] == "":
        lines.pop()
    lines = [ln[:-1] if ln.endswith("\r") else ln for ln in lines]
    if not lines or lines[0] != HEADER:
        head = lines[0][:120] if lines else ""
        raise Malformed(f"header mismatch: {head!r}")
    day_date = dt.date.fromisoformat(day)
    values: list[float] = []
    first_time = last_time = None
    before = after = 0
    prev = None
    for lineno, line in enumerate(lines[1:], start=2):
        parts = line.split(",")
        if len(parts) != 4:
            raise Malformed(f"line {lineno}: {len(parts)} fields")
        t_text, mjd_text, v_text, kind = parts
        if kind != "float":
            raise Malformed(f"line {lineno}: sqldataType {kind!r}")
        t = parse_time(t_text)
        if prev is not None and t < prev:
            raise Malformed(f"line {lineno}: time goes backwards {t_text}")
        prev = t
        try:
            mjd = float(mjd_text)
            v = float(v_text)
        except ValueError:
            raise Malformed(f"line {lineno}: unparsable number") from None
        want_mjd = (t - MJD_EPOCH).total_seconds() / 86400.0
        if abs(mjd - want_mjd) > MJD_TOL_DAYS:
            raise Malformed(f"line {lineno}: MJD {mjd_text} != theTime {t_text}")
        if not math.isfinite(v):
            raise Malformed(f"line {lineno}: non-finite euvalue {v_text!r}")
        d = t.date()
        if d < day_date:
            if values:
                raise Malformed(f"line {lineno}: earlier date after kept rows")
            before += 1
            continue
        if d > day_date:
            after += 1
            continue
        if after:
            raise Malformed(f"line {lineno}: kept row after a later date")
        if not -1.0 <= v <= 1.0:
            raise Unusable(f"line {lineno}: euvalue {v_text} outside [-1, 1]")
        values.append(v)
        if first_time is None:
            first_time = t_text
        last_time = t_text
    n = len(values)
    if n < MIN_ROWS:
        raise Unusable(f"only {n} rows dated {day} (< {MIN_ROWS})")
    if n > MAX_ROWS:
        raise Unusable(f"{n} rows dated {day} (> {MAX_ROWS})")
    distinct = len(set(values))
    if distinct < MIN_DISTINCT:
        raise Unusable(f"only {distinct} distinct values (< {MIN_DISTINCT})")
    return {
        "values": values,
        "rows_total": len(lines) - 1,
        "rows_kept": n,
        "rows_dropped_before": before,
        "rows_dropped_after": after,
        "first_time": first_time,
        "last_time": last_time,
        "distinct": distinct,
    }


def pack(values: list[float]) -> bytes:
    return struct.pack(f"<{len(values)}d", *values)


def main(argv: list[str]) -> int:
    if len(argv) != 4 or argv[1] != "check":
        print("usage: edb_day.py check <csv> <YYYY-MM-DD>", file=sys.stderr)
        return 64
    path, day = argv[2], argv[3]
    raw = open(path, "rb").read()
    try:
        info = parse_day(raw, day)
    except Malformed as exc:
        print(f"MALFORMED {os.path.basename(path)}: {exc}", file=sys.stderr)
        return 2
    except Unusable as exc:
        print(f"UNUSABLE {os.path.basename(path)}: {exc}", file=sys.stderr)
        return 3
    info.pop("values")
    info["csv_bytes"] = len(raw)
    info["csv_sha256"] = hashlib.sha256(raw).hexdigest()
    print(json.dumps(info, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
