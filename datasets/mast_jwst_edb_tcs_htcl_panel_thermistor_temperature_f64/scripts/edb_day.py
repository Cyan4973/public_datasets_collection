#!/usr/bin/env python3
"""Parse and validate one MAST JWST EDB daily CSV export of one TCS HTCL
instrument-panel thermistor mnemonic (ST_ZTC*A, see MNEMONICS).

Shared by download.sh (validation, replacement decision) and build.py
(sample emission). verify.sh deliberately does NOT import this module; it
carries its own reader.

Export format (MAST JWST EDB API, Download/file?uri=mast:jwstedb/<MNEMONIC>-
<start>-<end>.csv):

    theTime,MJD,euvalue,sqldataType
    2025-06-14 23:59:53.330000,60840.9999228009,280.6123138197,float
    2025-06-15 00:00:26.098000,60841.0003020602,280.8229264719,float
    ...
    2025-06-16 00:00:02.374000,60842.0000274769,281.0809445179,float

Kept-row rule: a row is kept for day D exactly when its theTime date prefix
equals D (YYYY-MM-DD). The API adds one boundary row from before the window
start and one from after the window end; both are dropped, so adjacent days
never share a row. Rows are kept in the returned (time) order; nothing is
resampled.

Sampling-regime rule: these mnemonics are telemetered every 32.768 s (about
2,636-2,637 rows per full UTC day; spacings print as 32.768 / 32.767 s because
theTime is truncated to milliseconds). A day is usable only when at least 99%
of its kept-row spacings are within 32.0..33.5 s and it holds 2,000..2,700
kept rows.

Heater-cycling rule (pre-declared, the screener's fill rule): a mnemonic-day
is usable only when it has at least 8 distinct values and no value covers 80%
or more of its rows. Passive (heater-idle) panels sit on 3-6 levels and are
excluded as a group by MNEMONICS; this rule catches a day on which a
heater-cycled panel went idle.

Lattice rule: every value is one entry of the onboard/ground thermistor
calibration dictionary, a smooth nonlinear lattice whose step grows from
0.023230 K at 279.95 K to 0.024239 K at 283.55 K (probed 2026-12-25 over 99
levels). For each pair of adjacent distinct values (a, b) of a day the ratio
r = (b - a) / step((a + b) / 2) must lie within 0.1 of a positive integer,
with step(T) the cubic fit below (worst probe residual 0.0004). Spacings
wider than 25 steps (coverage holes) are not tested, because the midpoint-step
approximation drifts over long gaps (0.004 at 20 steps). Values must
also carry at most 10 decimals (the CSV export lattice). A value off this
lattice means the calibration or the generation process changed: the day is
unusable.

Exit codes of the `check` command:
    0  valid day
    3  semantically unusable day (short/gappy, other cadence, idle heater,
       out of range, off lattice): download.sh replaces it by the next
       calendar day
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
# The seven heater-cycled A-side HTCL panel thermistors kept by this recipe.
MNEMONICS = (
    "ST_ZTC1FGSIA", "ST_ZTC1MIRIA", "ST_ZTC2FGSIA", "ST_ZTC2MIRIA",
    "ST_ZTC2NRCDA", "ST_ZTC3FGSIA", "ST_ZTC3NRCDA",
)
MIN_ROWS = 2_000            # nominal full day at 32.768 s = 2,636.7
MAX_ROWS = 2_700            # more rows = extra interleaved stream / other cadence
CADENCE_LO_US = 32_000_000
CADENCE_HI_US = 33_500_000
MIN_CADENCE_FRACTION = 0.99
MIN_DISTINCT = 8            # fewer levels = heater idle / passive regime
MAX_MODE_FRACTION = 0.80    # one value on >= 80% of the day = fill-like, unusable
MIN_K = 270.0               # gross sanity bounds of the ~280-283 K panels
MAX_K = 295.0
# Calibration-lattice local step model, step(T) = sum c_i * (T - 281)^i  [K]
STEP_COEFFS = (0.02346739426864079, 0.0002286262466253296,
               7.775767596172555e-06, 8.663944479547412e-06)
LATTICE_TOL = 0.1           # |r - round(r)| tolerance in units of one step
LATTICE_MAX_CHECK = 25      # wider holes are not tested (midpoint-step model drifts)
MJD_EPOCH = dt.datetime(1858, 11, 17)
MJD_TOL_DAYS = 2e-8         # ~1.7 ms; MJD text has 10 decimals (~8.6 us)


class Malformed(Exception):
    pass


class Unusable(Exception):
    pass


def lattice_step(t: float) -> float:
    x = t - 281.0
    return sum(c * x ** i for i, c in enumerate(STEP_COEFFS))


def lattice_ratios(levels: list[float]) -> list[tuple[float, float, float]]:
    """(a, b, r) for adjacent sorted distinct levels, r in local steps."""
    return [(a, b, (b - a) / lattice_step((a + b) / 2)) for a, b in zip(levels, levels[1:])]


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
    problem = None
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
        if problem is None:
            if not MIN_K <= v <= MAX_K:
                problem = f"line {lineno}: euvalue {v_text} outside {MIN_K:g}..{MAX_K:g} K"
            elif "." in v_text and len(v_text.split(".")[1]) > 10:
                problem = f"line {lineno}: euvalue {v_text} has more than 10 decimals"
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
    if problem:
        raise Unusable(problem)
    if n < MIN_ROWS:
        raise Unusable(f"only {n} rows dated {day} (< {MIN_ROWS})")
    if n > MAX_ROWS:
        raise Unusable(f"{n} rows dated {day} (> {MAX_ROWS})")
    cadence_fraction = on_cadence / (n - 1)
    if cadence_fraction < MIN_CADENCE_FRACTION:
        raise Unusable(f"only {cadence_fraction:.4f} of spacings at 32.768 s (< {MIN_CADENCE_FRACTION})")
    counts = collections.Counter(values)
    distinct = len(counts)
    if distinct < MIN_DISTINCT:
        raise Unusable(f"only {distinct} distinct values (< {MIN_DISTINCT}): heater idle")
    mode_fraction = counts.most_common(1)[0][1] / n
    if mode_fraction >= MAX_MODE_FRACTION:
        raise Unusable(f"one value holds {mode_fraction:.4f} of the day (>= {MAX_MODE_FRACTION})")
    levels = sorted(counts)
    worst = 0.0
    max_steps = 0
    for a, b, r in lattice_ratios(levels):
        k = round(r)
        if r > LATTICE_MAX_CHECK + 0.5:
            max_steps = max(max_steps, k)
            continue
        if k < 1 or abs(r - k) > LATTICE_TOL:
            raise Unusable(f"levels {a!r} -> {b!r} are {r:.4f} calibration steps apart (off lattice)")
        worst = max(worst, abs(r - k))
        max_steps = max(max_steps, k)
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
        "lattice_worst_residual": round(worst, 6),
        "lattice_max_gap_steps": max_steps,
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
