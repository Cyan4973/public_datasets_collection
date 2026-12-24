#!/usr/bin/env python3
"""Parse and validate one MAST JWST EDB daily CSV export of SA_ZADUCMDX.

Shared by download.sh (validation, replacement decision) and build.py
(sample emission). verify.sh deliberately does NOT import this module; it
carries its own reader.

Export format (MAST JWST EDB API, Download/file?uri=mast:jwstedb/<MNEMONIC>-
<start>-<end>.csv):

    theTime,MJD,euvalue,sqldataType
    2025-06-14 23:59:59.986000,60840.9999998380,0.0086411742,float
    2025-06-15 00:00:00.242000,60841.0000028009,0.0086411742,float
    ...

Kept-row rule: a row is kept for day D exactly when its theTime date prefix
equals D (YYYY-MM-DD). The API adds one boundary row from before the window
start (e.g. 23:59:59.x of D-1); it is dropped, so adjacent days never share a
row. Rows are kept in the returned (time) order; nothing is resampled.

Sampling-regime rule: the science-operations cadence of this mnemonic is
256 ms (337,500 rows per full UTC day). Commissioning-era exports used other
cadences (1.024 s in 2022-01, 64 ms in 2022-03). A day is usable only when at
least 99% of its kept-row spacings are within 250..262 ms and it holds
320,000..345,000 kept rows; anything else is a different sampling regime or a
gappy day and is replaced.

Exit codes of the `check` command:
    0  valid day
    3  semantically unusable day (short/gappy, other cadence, degenerate,
       out of range): download.sh replaces it by the next calendar day
    2  malformed export (wrong header, non-float type, unparsable row,
       time disorder, MJD/time mismatch, non-finite value): fatal
"""
from __future__ import annotations

import collections
import datetime as dt
import hashlib
import json
import math
import os
import struct
import sys

HEADER = "theTime,MJD,euvalue,sqldataType"
MIN_ROWS = 320_000          # nominal full day at 256 ms = 337,500 (~95% floor)
MAX_ROWS = 345_000          # more rows = extra interleaved stream / other cadence
CADENCE_LO_US = 250_000
CADENCE_HI_US = 262_000
MIN_CADENCE_FRACTION = 0.99
MIN_DISTINCT = 1_000        # safe-mode / no-fine-guidance guard
MAX_MODE_FRACTION = 0.80    # one value over 80% of the day = degenerate
MAX_ABS_ASEC = 3600.0       # gross sanity bound (1 degree on the sky)
MJD_EPOCH = dt.datetime(1858, 11, 17)
MJD_TOL_DAYS = 2e-8         # ~1.7 ms; MJD text has 10 decimals (~8.6 us)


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
    prev_kept = None
    on_cadence = 0
    out_of_range = None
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
        if abs(v) > MAX_ABS_ASEC and out_of_range is None:
            out_of_range = f"line {lineno}: euvalue {v_text} outside +-{MAX_ABS_ASEC:g} asec"
        if prev_kept is not None:
            gap = t - prev_kept
            us = gap.days * 86_400_000_000 + gap.seconds * 1_000_000 + gap.microseconds
            if CADENCE_LO_US <= us <= CADENCE_HI_US:
                on_cadence += 1
        prev_kept = t
        values.append(v)
        if first_time is None:
            first_time = t_text
        last_time = t_text
    n = len(values)
    if out_of_range:
        raise Unusable(out_of_range)
    if n < MIN_ROWS:
        raise Unusable(f"only {n} rows dated {day} (< {MIN_ROWS})")
    if n > MAX_ROWS:
        raise Unusable(f"{n} rows dated {day} (> {MAX_ROWS})")
    cadence_fraction = on_cadence / (n - 1)
    if cadence_fraction < MIN_CADENCE_FRACTION:
        raise Unusable(f"only {cadence_fraction:.4f} of spacings at 256 ms (< {MIN_CADENCE_FRACTION})")
    counts = collections.Counter(values)
    distinct = len(counts)
    if distinct < MIN_DISTINCT:
        raise Unusable(f"only {distinct} distinct values (< {MIN_DISTINCT})")
    mode_fraction = counts.most_common(1)[0][1] / n
    if mode_fraction > MAX_MODE_FRACTION:
        raise Unusable(f"one value holds {mode_fraction:.4f} of the day (> {MAX_MODE_FRACTION})")
    return {
        "values": values,
        "rows_total": len(lines) - 1,
        "rows_kept": n,
        "rows_dropped_before": before,
        "rows_dropped_after": after,
        "first_time": first_time,
        "last_time": last_time,
        "distinct": distinct,
        "mode_fraction": round(mode_fraction, 6),
        "cadence_fraction": round(cadence_fraction, 6),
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
