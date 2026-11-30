#!/usr/bin/env python3
"""Reject a downloaded MMSDM DISPATCHPRICE zip unless it is semantically valid.

Usage: validate_zip.py ZIP_PATH UPSTREAM_NAME YYYYMM

Checks: readable zip with exactly one CSV member named after the upstream
file, every member CRC verified while streaming, AEMO 'C' report header naming
DVD_DISPATCHPRICE, an 'I,DISPATCH,PRICE,<ver>' header carrying SETTLEMENTDATE,
REGIONID, INTERVENTION and RRP, at least 1,000 'D,DISPATCH,PRICE' rows whose
SETTLEMENTDATE falls in the declared month window, and an END OF REPORT footer.
"""
from __future__ import annotations

import csv
import io
import sys
import zipfile

REQUIRED = ("SETTLEMENTDATE", "REGIONID", "INTERVENTION", "RRP")


def main() -> int:
    path, upstream, month = sys.argv[1], sys.argv[2], sys.argv[3]
    expected_member = upstream[:-4] + ".CSV"
    with zipfile.ZipFile(path) as archive:
        infos = archive.infolist()
        if len(infos) != 1:
            raise SystemExit(f"expected one member, found {[i.filename for i in infos]}")
        info = infos[0]
        if info.filename.upper() != expected_member.upper():
            raise SystemExit(f"unexpected member {info.filename!r}, expected {expected_member!r}")
        header = None
        d_rows = 0
        in_month = 0
        first = None
        footer = False
        with archive.open(info) as raw:  # ZipExtFile checks CRC32 at EOF
            text = io.TextIOWrapper(raw, encoding="ascii", newline="")
            for row in csv.reader(text):
                if not row:
                    continue
                if first is None:
                    first = row
                    if row[0] != "C" or "DVD_DISPATCHPRICE" not in row:
                        raise SystemExit(f"bad report header: {row[:4]}")
                    continue
                kind = row[0]
                if kind == "I" and row[1:3] == ["DISPATCH", "PRICE"]:
                    cols = row[4:]
                    missing = [c for c in REQUIRED if c not in cols]
                    if missing:
                        raise SystemExit(f"header lacks {missing}")
                    header = {name: i for i, name in enumerate(row)}
                elif kind == "D" and row[1:3] == ["DISPATCH", "PRICE"]:
                    if header is None:
                        raise SystemExit("D row before I header")
                    d_rows += 1
                    sd = row[header["SETTLEMENTDATE"]]
                    if sd[:4] + sd[5:7] == month:
                        in_month += 1
                elif kind == "C" and len(row) > 1 and row[1] == "END OF REPORT":
                    footer = True
    if header is None or d_rows < 1000 or in_month < 1000:
        raise SystemExit(f"too few DISPATCHPRICE rows: d_rows={d_rows} in_month={in_month}")
    if not footer:
        raise SystemExit("missing END OF REPORT footer (truncated CSV?)")
    print(f"zip_validation=ok month={month} member={info.filename} d_rows={d_rows} in_month={in_month}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
