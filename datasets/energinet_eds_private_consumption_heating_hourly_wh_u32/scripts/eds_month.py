#!/usr/bin/env python3
"""Parse and validate one monthly PrivateConsumptionHeatingHour CSV export.

Shared by download.sh (payload validation) and build (sample emission).
verify uses its own, independent parser (eds_verify.py).

Expected payload (Energi Data Service /download?format=csv with the column
projection and sort documented in the README):

  UTF-8 BOM, ';'-separated, '\n' line ends, header
  TimeUTC;MunicipalityCode;HousingCategory;HeatingCategory;ConsumptionkWh
  rows like  2021-01-01 00:00:00;101;Andet;Andet;2092,348000

Rules (any violation rejects the whole month, nothing is skipped):
  * exact header, 5 fields per row, TimeUTC 'YYYY-MM-DD HH:00:00' inside the
    requested UTC month, MunicipalityCode an integer 101..999;
  * ConsumptionkWh matches ^[0-9]+(,[0-9]+)?$, digits after the 3rd decimal
    are all zero (the source lattice is 0.001 kWh), value in Wh is >= 0 and
    < 2**32;
  * (TimeUTC, MunicipalityCode) non-decreasing in file order, the full key
    (TimeUTC, MunicipalityCode, HousingCategory, HeatingCategory) unique;
  * every UTC hour of the month present; the LAST hour of the month (where a
    cut-off time-sorted export would end in a partial hour) has at least
    max(500, 0.95 * median hourly row count) rows (truncation guard);
  * earlier hours below that floor are published reduced-cell hours (e.g.
    2021-09-07 22:00 .. 2021-09-08 21:00 UTC, one Danish day, publishes 306
    coarser cells per hour instead of ~635, identically on every fetch); they
    are kept as published, but each must have >= 250 rows and at most 25 % of
    the month's hours may be reduced.
"""
import calendar
import hashlib
import re
import sys
from array import array

HEADER = "TimeUTC;MunicipalityCode;HousingCategory;HeatingCategory;ConsumptionkWh"
VALUE_RE = re.compile(r"^([0-9]+)(?:,([0-9]+))?$")
TIME_RE = re.compile(r"^(\d{4})-(\d{2})-(\d{2}) (\d{2}):00:00$")
MIN_CELLS_PER_HOUR = 500
MIN_HOUR_FRACTION = 0.95
MIN_REDUCED_CELLS_PER_HOUR = 250
MAX_REDUCED_HOUR_FRACTION = 0.25


class MonthError(ValueError):
    pass


def parse_month(path, year, month):
    """Return (values array('I') in file order, stats dict). Raises MonthError."""
    with open(path, "rb") as fh:
        raw = fh.read()
    sha256 = hashlib.sha256(raw).hexdigest()
    if not raw.startswith(b"\xef\xbb\xbf"):
        raise MonthError("missing UTF-8 BOM")
    try:
        text = raw[3:].decode("utf-8")
    except UnicodeDecodeError as exc:
        raise MonthError(f"not UTF-8: {exc}")
    lines = text.split("\n")
    if lines and lines[-1] == "":
        lines.pop()
    if not lines or lines[0].rstrip("\r") != HEADER:
        raise MonthError(f"bad header: {lines[0][:120] if lines else ''!r}")
    ndays = calendar.monthrange(year, month)[1]
    expected_hours = ndays * 24
    values = array("I")
    per_hour = {}
    seen = set()
    prev = None
    max_frac_digits = 0
    for lineno, line in enumerate(lines[1:], start=2):
        line = line.rstrip("\r")
        parts = line.split(";")
        if len(parts) != 5:
            raise MonthError(f"line {lineno}: {len(parts)} fields")
        t, muni, housing, heating, val = parts
        m = TIME_RE.match(t)
        if not m:
            raise MonthError(f"line {lineno}: bad TimeUTC {t!r}")
        y, mo, d, h = (int(x) for x in m.groups())
        if y != year or mo != month or not (1 <= d <= ndays) or h > 23:
            raise MonthError(f"line {lineno}: TimeUTC {t!r} outside {year}-{month:02d}")
        hour_idx = (d - 1) * 24 + h
        if not muni.isdigit() or not (101 <= int(muni) <= 999):
            raise MonthError(f"line {lineno}: bad MunicipalityCode {muni!r}")
        mcode = int(muni)
        if not housing or not heating:
            raise MonthError(f"line {lineno}: empty category")
        key = (hour_idx, mcode)
        if prev is not None and key < prev:
            raise MonthError(f"line {lineno}: (TimeUTC, MunicipalityCode) order broken")
        prev = key
        full = (hour_idx, mcode, housing, heating)
        if full in seen:
            raise MonthError(f"line {lineno}: duplicate key {full}")
        seen.add(full)
        vm = VALUE_RE.match(val)
        if not vm:
            raise MonthError(f"line {lineno}: bad ConsumptionkWh {val!r}")
        whole, frac = vm.group(1), vm.group(2) or ""
        max_frac_digits = max(max_frac_digits, len(frac))
        if frac[3:].strip("0"):
            raise MonthError(f"line {lineno}: value {val!r} off the 0.001 kWh lattice")
        wh = int(whole) * 1000 + int((frac[:3] + "000")[:3])
        if wh < 0 or wh >= 2**32:
            raise MonthError(f"line {lineno}: value {val!r} -> {wh} Wh out of [0, 2^32)")
        values.append(wh)
        per_hour[hour_idx] = per_hour.get(hour_idx, 0) + 1
    if len(per_hour) != expected_hours:
        raise MonthError(f"{len(per_hour)} distinct hours, expected {expected_hours}")
    counts = sorted(per_hour.values())
    median = counts[len(counts) // 2]
    floor = max(MIN_CELLS_PER_HOUR, MIN_HOUR_FRACTION * median)
    last = per_hour[expected_hours - 1]
    if last < floor:
        raise MonthError(f"last hour has {last} rows < floor {floor:.1f} (median {median}): truncated?")
    reduced = sum(1 for c in counts if c < floor)
    if counts[0] < MIN_REDUCED_CELLS_PER_HOUR:
        raise MonthError(f"hour with {counts[0]} rows < {MIN_REDUCED_CELLS_PER_HOUR} (median {median})")
    if reduced > MAX_REDUCED_HOUR_FRACTION * expected_hours:
        raise MonthError(f"{reduced} hours below floor {floor:.1f} (median {median}) > "
                         f"{MAX_REDUCED_HOUR_FRACTION:.0%} of {expected_hours}")
    stats = {
        "bytes": len(raw),
        "sha256": sha256,
        "rows": len(values),
        "hours": len(per_hour),
        "min_cells_per_hour": counts[0],
        "median_cells_per_hour": median,
        "max_cells_per_hour": counts[-1],
        "reduced_hours": reduced,
        "min_wh": min(values),
        "max_wh": max(values),
        "max_fraction_digits": max_frac_digits,
    }
    return values, stats


def main(argv):
    if len(argv) != 4:
        print("usage: eds_month.py FILE YEAR MONTH", file=sys.stderr)
        return 2
    path, year, month = argv[1], int(argv[2]), int(argv[3])
    try:
        values, st = parse_month(path, year, month)
    except MonthError as exc:
        print(f"INVALID {path}: {exc}", file=sys.stderr)
        return 1
    print(
        f"ok month={year}-{month:02d} bytes={st['bytes']} sha256={st['sha256']} rows={st['rows']} "
        f"hours={st['hours']} cells_per_hour={st['min_cells_per_hour']}/{st['median_cells_per_hour']}/"
        f"{st['max_cells_per_hour']} reduced_hours={st['reduced_hours']} wh={st['min_wh']}..{st['max_wh']}"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
