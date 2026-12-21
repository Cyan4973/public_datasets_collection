#!/usr/bin/env python3
"""Local-file helpers for download.sh (no network I/O here; curl does that).

Subcommands:
  months  <year.json> <year> <start> <end>
      print the month numbers listed by the year listing that intersect
      [start, end]; fatal if a needed month is missing from the listing.
  days    <month.json> <year> <month> <start> <end>
      print YYYY-MM-DD for every listed day inside [start, end]; fatal if the
      listing does not contain every calendar day of that month inside the
      range (the archive lists header-only days too).
  validate <date> <csv>
      semantic validation of one UALF day file; prints the row count.
  inventory <download_dir> <days.txt>
      writes download_inventory.tsv (date, rows, bytes, sha256) to stdout.
"""
import calendar
import datetime as dt
import hashlib
import json
import sys
from pathlib import Path

HEADER = (
    "version;year;month;day;hours;minutes;seconds;nanoseconds;lat;lon;peakCurrent;"
    "multiplicity;numberOfSensors;degreesOfFreedom;ellipseAngle;semiMajorAxis;"
    "semiMinorAxis;chiSquareValue;riseTime;peakToZeroTime;maxRateOfRise;"
    "cloudIndicator;angleIndicator;signalIndicator;timingIndicator"
)
NFIELDS = 25


def die(msg: str) -> None:
    print(f"FATAL: {msg}", file=sys.stderr)
    sys.exit(1)


def parse_date(text: str) -> dt.date:
    return dt.date.fromisoformat(text)


def load_json(path: str) -> dict:
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        die(f"{path}: not valid JSON ({exc})")
    return {}


def cmd_months(year_json: str, year: str, start: str, end: str) -> None:
    doc = load_json(year_json)
    if str(doc.get("key")) != year or not isinstance(doc.get("month"), list):
        die(f"{year_json}: unexpected year listing (key={doc.get('key')!r})")
    listed = {int(m["key"]) for m in doc["month"]}
    s, e, y = parse_date(start), parse_date(end), int(year)
    for m in range(1, 13):
        first = dt.date(y, m, 1)
        last = dt.date(y, m, calendar.monthrange(y, m)[1])
        if last < s or first > e:
            continue
        if m not in listed:
            die(f"year {y}: month {m} needed but not listed")
        print(m)


def cmd_days(month_json: str, year: str, month: str, start: str, end: str) -> None:
    doc = load_json(month_json)
    if str(doc.get("key")) != str(int(month)) or not isinstance(doc.get("day"), list):
        die(f"{month_json}: unexpected month listing (key={doc.get('key')!r})")
    y, m = int(year), int(month)
    expect_title = f"{y:04d}-{m:02d}"
    if doc.get("title") != expect_title:
        die(f"{month_json}: title {doc.get('title')!r} != {expect_title}")
    listed = {int(d["key"]) for d in doc["day"]}
    s, e = parse_date(start), parse_date(end)
    for d in range(1, calendar.monthrange(y, m)[1] + 1):
        date = dt.date(y, m, d)
        if date < s or date > e:
            continue
        if d not in listed:
            die(f"{date} inside the pinned range but not listed by the archive")
        print(date.isoformat())


def validate(date_text: str, path: str) -> int:
    date = parse_date(date_text)
    try:
        raw = Path(path).read_bytes()
    except OSError as exc:
        die(f"{path}: {exc}")
    try:
        text = raw.decode("ascii")
    except UnicodeDecodeError:
        die(f"{path}: not ASCII")
    if "\r" in text:
        die(f"{path}: CR characters present")
    if not text.endswith("\n"):
        die(f"{path}: missing final newline (truncated?)")
    lines = text[:-1].split("\n")
    if lines[0] != HEADER:
        die(f"{path}: header mismatch: {lines[0][:120]!r}")
    rows = 0
    for lineno, line in enumerate(lines[1:], start=2):
        f = line.split(";")
        if len(f) != NFIELDS:
            die(f"{path}:{lineno}: {len(f)} fields")
        if f[0] != "0":
            die(f"{path}:{lineno}: UALF version {f[0]!r} != '0'")
        ints = f[1:8]
        if not all(x.isdigit() for x in ints):
            die(f"{path}:{lineno}: non-integer time field {ints}")
        y, mo, d, h, mi, s, ns = (int(x) for x in ints)
        if (y, mo, d) != (date.year, date.month, date.day):
            die(f"{path}:{lineno}: row date {y}-{mo}-{d} != file date {date}")
        if not (h < 24 and mi < 60 and ns < 1_000_000_000):
            die(f"{path}:{lineno}: time field out of range {ints}")
        if s == 60:
            die(f"{path}:{lineno}: leap-second row (seconds=60); no leap second exists in the pinned era")
        if s > 60:
            die(f"{path}:{lineno}: seconds={s}")
        rows += 1
    return rows


def cmd_inventory(download_dir: str, days_txt: str) -> None:
    base = Path(download_dir)
    print("date\trows\tbytes\tsha256")
    for date in Path(days_txt).read_text().split():
        p = base / date[:4] / f"{date}.csv"
        rows = validate(date, str(p))
        data = p.read_bytes()
        print(f"{date}\t{rows}\t{len(data)}\t{hashlib.sha256(data).hexdigest()}")


def main() -> None:
    if len(sys.argv) < 2:
        die(__doc__)
    cmd, args = sys.argv[1], sys.argv[2:]
    if cmd == "months" and len(args) == 4:
        cmd_months(*args)
    elif cmd == "days" and len(args) == 5:
        cmd_days(*args)
    elif cmd == "validate" and len(args) == 2:
        print(validate(*args))
    elif cmd == "inventory" and len(args) == 2:
        cmd_inventory(*args)
    else:
        die(__doc__)


if __name__ == "__main__":
    main()
