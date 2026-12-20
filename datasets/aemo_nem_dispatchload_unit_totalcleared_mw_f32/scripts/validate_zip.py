#!/usr/bin/env python3
"""Reject a downloaded MMSDM DISPATCHLOAD zip unless it is semantically valid.

Usage: validate_zip.py ZIP_PATH UPSTREAM_NAME YYYYMM

Checks: readable zip with exactly one CSV member named after the upstream file,
the member CRC verified while streaming (ZipExtFile checks CRC32 at EOF), an
AEMO 'C' report header naming DVD_DISPATCHLOAD, an 'I,DISPATCH,UNIT_SOLUTION,<ver>'
header carrying SETTLEMENTDATE, RUNNO, DUID, INTERVENTION, TOTALCLEARED and
LASTCHANGED, at least 1,000,000 'D,DISPATCH,UNIT_SOLUTION' rows whose
SETTLEMENTDATE falls in the declared month, at least 300 distinct DUIDs, and an
END OF REPORT footer (guards against truncated payloads).
"""
from __future__ import annotations

import sys
import zipfile

REQUIRED = ("SETTLEMENTDATE", "RUNNO", "DUID", "INTERVENTION", "TOTALCLEARED", "LASTCHANGED")
I_PREFIX = b"I,DISPATCH,UNIT_SOLUTION,"
D_PREFIX = b"D,DISPATCH,UNIT_SOLUTION,"


def main() -> int:
    path, upstream, month = sys.argv[1], sys.argv[2], sys.argv[3]
    expected_member = upstream[:-4] + ".CSV"
    want = f'"{month[:4]}/{month[4:]}/'.encode()
    with zipfile.ZipFile(path) as archive:
        infos = archive.infolist()
        if len(infos) != 1:
            raise SystemExit(f"expected one member, found {[i.filename for i in infos]}")
        info = infos[0]
        if info.filename.upper() != expected_member.upper():
            raise SystemExit(f"unexpected member {info.filename!r}, expected {expected_member!r}")
        cols = None
        d_rows = in_month = 0
        duids: set[bytes] = set()
        first = None
        footer = False
        with archive.open(info) as fh:
            for line in fh:
                if first is None:
                    first = line
                    if not line.startswith(b"C,") or b"DVD_DISPATCHLOAD" not in line:
                        raise SystemExit(f"bad report header: {line[:120]!r}")
                    continue
                if line.startswith(D_PREFIX):
                    if cols is None:
                        raise SystemExit("D row before I header")
                    f = line.split(b",", cols["DUID"] + 1)
                    d_rows += 1
                    if f[cols["SETTLEMENTDATE"]].startswith(want):
                        in_month += 1
                    duids.add(f[cols["DUID"]])
                elif line.startswith(I_PREFIX):
                    names = line.rstrip(b"\r\n").decode("ascii").split(",")
                    missing = [c for c in REQUIRED if c not in names[4:]]
                    if missing:
                        raise SystemExit(f"header lacks {missing}")
                    cols = {c: i for i, c in enumerate(names)}
                elif line.startswith(b"C,") and b"END OF REPORT" in line:
                    footer = True
    if cols is None or in_month < 1_000_000 or len(duids) < 300:
        raise SystemExit(f"too few UNIT_SOLUTION rows: d_rows={d_rows} in_month={in_month} duids={len(duids)}")
    if not footer:
        raise SystemExit("missing END OF REPORT footer (truncated CSV?)")
    print(f"zip_validation=ok month={month} member={info.filename} d_rows={d_rows} "
          f"in_month={in_month} duids={len(duids)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
