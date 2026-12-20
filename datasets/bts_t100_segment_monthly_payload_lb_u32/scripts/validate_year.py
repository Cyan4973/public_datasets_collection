#!/usr/bin/env python3
"""Semantic validation of one downloaded TranStats T-100 Segment (All Carriers)
data-year zip.

Usage: validate_year.py ZIP YEAR

Checks: real ZIP with CRC-clean members; exactly one CSV data member named
T_T100_SEGMENT_ALL_CARRIER.csv (plus optional Documentation.csv); the header
is exactly the requested column set (any order); every row has that many
fields; YEAR equals the requested year; MONTH covers 1..12; PAYLOAD is
'<digits>.<2 digits>' and < 2^32, with at most max(25, 0.01% of rows) values
whose hundredths are not '00' (a rare source anomaly, e.g. one '22132.50' row
in 2002; build drops such rows from the integer stream and counts them); DATA_SOURCE is one of DU/IU/DF/IF; the year has a
plausible row count (>= 100,000 rows, >= 80,000 U.S.-carrier rows).

On success prints one TSV line:
  YEAR  rows  us_rows  canonical_sha256
where canonical_sha256 is the sha256 of the rows rendered in the fixed column
order COLUMNS, sorted, joined with '\n'. It is independent of the zip name,
zip timestamps, server column order and server row order, so it can be pinned.
"""
import csv
import hashlib
import io
import re
import sys
import zipfile

COLUMNS = ["YEAR", "MONTH", "UNIQUE_CARRIER", "ORIGIN", "DEST", "AIRCRAFT_TYPE",
           "AIRCRAFT_CONFIG", "CLASS", "DATA_SOURCE", "PAYLOAD"]
DATA_MEMBER = "T_T100_SEGMENT_ALL_CARRIER.csv"
PAYLOAD_RE = re.compile(r"^(\d+)\.(\d\d)$")
MAX_FRAC_ABS = 25
MAX_FRAC_SHARE = 1e-4
MIN_ROWS = 100_000
MIN_US_ROWS = 80_000


def fail(msg):
    print("validate_year: FAIL " + msg, file=sys.stderr)
    sys.exit(1)


def main():
    path, year = sys.argv[1], sys.argv[2]
    try:
        zf = zipfile.ZipFile(path)
    except zipfile.BadZipFile as exc:
        fail("not a zip: %s" % exc)
    names = sorted(zf.namelist())
    if DATA_MEMBER not in names or not set(names) <= {DATA_MEMBER, "Documentation.csv"}:
        fail("unexpected members %r" % names)
    bad = zf.testzip()
    if bad is not None:
        fail("CRC failure in %s" % bad)
    with zf.open(DATA_MEMBER) as raw:
        reader = csv.reader(io.TextIOWrapper(raw, encoding="utf-8", newline=""))
        header = next(reader)
        if sorted(header) != sorted(COLUMNS):
            fail("header %r != expected column set" % header)
        pos = [header.index(c) for c in COLUMNS]
        i_year, i_month, i_ds, i_pay = (header.index(c) for c in ("YEAR", "MONTH", "DATA_SOURCE", "PAYLOAD"))
        rows = []
        months = set()
        us_rows = 0
        frac = []
        for n, row in enumerate(reader, start=2):
            if len(row) != len(header):
                fail("line %d has %d fields" % (n, len(row)))
            if row[i_year] != year:
                fail("line %d YEAR=%r" % (n, row[i_year]))
            months.add(row[i_month])
            m = PAYLOAD_RE.match(row[i_pay])
            if not m:
                fail("line %d PAYLOAD=%r not '<digits>.<2 digits>'" % (n, row[i_pay]))
            if m.group(2) != "00":
                frac.append((n, row[i_pay]))
            if int(m.group(1)) >= 1 << 32:
                fail("line %d PAYLOAD=%r >= 2^32" % (n, row[i_pay]))
            ds = row[i_ds]
            if ds not in ("DU", "IU", "DF", "IF"):
                fail("line %d DATA_SOURCE=%r" % (n, ds))
            if ds.endswith("U"):
                us_rows += 1
            rows.append(",".join(row[p] for p in pos))
    if months != {str(m) for m in range(1, 13)}:
        fail("months present %r" % sorted(months, key=lambda s: (len(s), s)))
    if len(rows) < MIN_ROWS or us_rows < MIN_US_ROWS:
        fail("implausible row counts rows=%d us_rows=%d" % (len(rows), us_rows))
    if len(frac) > max(MAX_FRAC_ABS, MAX_FRAC_SHARE * len(rows)):
        fail("%d non-integer PAYLOAD values (first %r) exceed the anomaly cap" % (len(frac), frac[:3]))
    if frac:
        print("validate_year: note %d non-integer PAYLOAD value(s) %r" % (len(frac), frac[:5]), file=sys.stderr)
    rows.sort()
    digest = hashlib.sha256("\n".join(rows).encode("utf-8")).hexdigest()
    print("%s\t%d\t%d\t%s" % (year, len(rows), us_rows, digest))


if __name__ == "__main__":
    main()
