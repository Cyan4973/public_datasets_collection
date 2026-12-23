#!/usr/bin/env python3
"""Download-side validation for the Portland I-205 loop recipe (stdlib only).

  dlcheck.py meta <view.json>            licence / identity evidence
  dlcheck.py list                        detector<TAB>url<TAB>local file
  dlcheck.py csv <det_N.csv.gz> <N>      semantic check of one SODA CSV export

The csv check rejects any payload that is not the complete, ordered export of
one detector: exact header, exactly ROWS_PER_DETECTOR rows, one detectorid,
strictly increasing starttime on the 20-s grid inside the pinned period,
integer-or-empty volume/speed in 0..255 and status in 0..5. Socrata can end a
response early with HTTP 200, so the row count is the main truncation guard.
"""
import gzip
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import pins  # noqa: E402


def die(msg):
    print("FATAL: " + msg, file=sys.stderr)
    sys.exit(1)


def parse_ts(s):
    # "2011-09-15T07:00:00.000Z" -> seconds since 2011-09-15T00:00:00Z
    if len(s) != 24 or s[10] != "T" or not s.endswith(".000Z"):
        raise ValueError(s)
    y, mo, d = int(s[0:4]), int(s[5:7]), int(s[8:10])
    hh, mm, ss = int(s[11:13]), int(s[14:16]), int(s[17:19])
    if y != 2011:
        raise ValueError(s)
    mdays = [31, 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31]
    doy = sum(mdays[: mo - 1]) + d - 1
    return ((doy - 257) * 86400) + hh * 3600 + mm * 60 + ss  # 257 = doy of Sep 15 (0-based)


def check_meta(path):
    with open(path, "rb") as f:
        d = json.load(f)
    if d.get("id") != pins.VIEW_ID:
        die("view id %r != %s" % (d.get("id"), pins.VIEW_ID))
    if d.get("licenseId") != pins.LICENSE_ID:
        die("licenseId %r != %s" % (d.get("licenseId"), pins.LICENSE_ID))
    lic = d.get("license") or {}
    if lic.get("name") != pins.LICENSE_NAME or lic.get("termsLink") != pins.LICENSE_TERMS:
        die("licence block changed: %r" % lic)
    if d.get("rowsUpdatedAt") != pins.ROWS_UPDATED_AT:
        die("rowsUpdatedAt %r != pinned %d (table changed; re-pin)" % (d.get("rowsUpdatedAt"), pins.ROWS_UPDATED_AT))
    cols = {c.get("fieldName") for c in d.get("columns", [])}
    for c in pins.SELECT:
        if c not in cols:
            die("column %s missing from view" % c)
    print("meta ok: %s licenseId=%s rowsUpdatedAt=%s" % (d.get("name"), d.get("licenseId"), d.get("rowsUpdatedAt")))


def check_csv(path, det):
    t_first = parse_ts(pins.FIRST_STARTTIME)
    t_last = parse_ts(pins.LAST_STARTTIME)
    want_det = '"%d"' % det
    n = 0
    prev = None
    with gzip.open(path, "rt", encoding="ascii", newline="") as f:
        header = f.readline().rstrip("\r\n")
        if header != pins.HEADER_LINE:
            die("%s: header %r" % (path, header))
        for line in f:
            line = line.rstrip("\r\n")
            parts = line.split(",")
            if len(parts) != 5:
                die("%s: malformed row %r" % (path, line))
            if parts[0] != want_det:
                die("%s: detectorid %r" % (path, parts[0]))
            ts = parts[1]
            if not (ts.startswith('"') and ts.endswith('"')):
                die("%s: bad starttime %r" % (path, ts))
            try:
                t = parse_ts(ts[1:-1])
            except ValueError:
                die("%s: bad starttime %r" % (path, ts))
            if t % 20 or t < t_first or t > t_last:
                die("%s: starttime off grid/out of range %r" % (path, ts))
            if prev is not None and t <= prev:
                die("%s: starttime not strictly increasing at %r" % (path, ts))
            prev = t
            for name, tok, hi in (("volume", parts[2], 255), ("speed", parts[3], 255), ("status", parts[4], 5)):
                if tok == "":
                    if name == "status":
                        die("%s: empty status at %r" % (path, ts))
                    continue
                if not (tok.startswith('"') and tok.endswith('"')) or not tok[1:-1].isdigit():
                    die("%s: non-integer %s %r at %r" % (path, name, tok, ts))
                if int(tok[1:-1]) > hi:
                    die("%s: %s %r out of range at %r" % (path, name, tok, ts))
            n += 1
    if n != pins.ROWS_PER_DETECTOR:
        die("%s: %d rows, pinned %d (truncated or changed export)" % (path, n, pins.ROWS_PER_DETECTOR))
    print("csv ok det=%d rows=%d" % (det, n))


def main():
    if len(sys.argv) < 2:
        die("usage")
    mode = sys.argv[1]
    if mode == "meta":
        check_meta(sys.argv[2])
    elif mode == "list":
        for det in pins.SPEED_TRAP_DETECTORS:
            print("%d\t%s\t%s" % (det, pins.csv_url(det), pins.local_file(det)))
    elif mode == "csv":
        check_csv(sys.argv[2], int(sys.argv[3]))
    else:
        die("unknown mode %s" % mode)


if __name__ == "__main__":
    main()
