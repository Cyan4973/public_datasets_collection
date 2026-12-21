#!/usr/bin/env python3
"""Semantic validation of one FIA DataMart {ST}_P2VEG_SUBP_STRUCTURE.zip.

Usage: validate_zip.py <zip_path> <state_abbr> <statecd> <inventory_json_out>

Rejects HTML error pages served with HTTP 200, truncated or corrupt ZIPs
(CRC check over every member), unexpected members, a header that differs
from the pinned P2VEG_SUBP_STRUCTURE schema, rows of the wrong width,
STATECD values that do not belong to the requested state, COVER_PCT values
that are non-integral or outside 0..100, and tables with fewer than 1,000
COVER_PCT values. Writes a small JSON inventory on success.
"""
from __future__ import annotations

import csv
import io
import json
import sys
import zipfile
from pathlib import Path

EXPECTED_HEADER = [
    "CN", "PLT_CN", "STATECD", "UNITCD", "COUNTYCD", "PLOT", "INVYR", "SUBP",
    "CONDID", "GROWTH_HABIT_CD", "LAYER", "COVER_PCT", "CREATED_DATE",
    "MODIFIED_DATE", "CYCLE", "SUBCYCLE",
]
MIN_VALUES = 1000


def fail(msg: str) -> None:
    raise SystemExit(f"validate_zip: {msg}")


def main() -> None:
    if len(sys.argv) != 5:
        fail("usage: validate_zip.py <zip> <state> <statecd> <inventory_out>")
    path = Path(sys.argv[1])
    state = sys.argv[2]
    statecd = int(sys.argv[3])
    inv_out = Path(sys.argv[4])

    head = path.read_bytes()[:512]
    if not head.startswith(b"PK\x03\x04"):
        low = head.lstrip().lower()
        kind = "HTML" if (low.startswith(b"<") or b"<html" in low) else "non-ZIP"
        fail(f"{path.name}: payload is {kind}, not a ZIP archive")
    try:
        zf = zipfile.ZipFile(path)
    except zipfile.BadZipFile as exc:
        fail(f"{path.name}: bad/truncated ZIP: {exc}")
    with zf:
        bad = zf.testzip()
        if bad is not None:
            fail(f"{path.name}: CRC failure in member {bad}")
        names = zf.namelist()
        expected_member = f"{state}_P2VEG_SUBP_STRUCTURE.csv"
        if names != [expected_member]:
            fail(f"{path.name}: expected exactly [{expected_member}], found {names}")
        info = zf.getinfo(expected_member)
        rows = 0
        blanks = 0
        hist = [0] * 101
        with zf.open(info) as raw:
            text = io.TextIOWrapper(raw, encoding="utf-8-sig", newline="")
            reader = csv.reader(text)
            header = next(reader, None)
            if header is None:
                fail(f"{expected_member}: empty CSV")
            header = [h.strip() for h in header]
            if header != EXPECTED_HEADER:
                fail(f"{expected_member}: header mismatch: {header}")
            ci = header.index("COVER_PCT")
            si = header.index("STATECD")
            width = len(header)
            for lineno, rec in enumerate(reader, start=2):
                if len(rec) != width:
                    fail(f"{expected_member}:{lineno}: width {len(rec)} != {width}")
                if int(rec[si]) != statecd:
                    fail(f"{expected_member}:{lineno}: STATECD {rec[si]} != {statecd}")
                rows += 1
                cell = rec[ci].strip()
                if cell == "":
                    blanks += 1
                    continue
                val = float(cell)
                if val != int(val):
                    fail(f"{expected_member}:{lineno}: non-integral COVER_PCT {cell!r}")
                iv = int(val)
                if not 0 <= iv <= 100:
                    fail(f"{expected_member}:{lineno}: COVER_PCT {iv} outside 0..100")
                hist[iv] += 1
    values = rows - blanks
    if values < MIN_VALUES:
        fail(f"{expected_member}: only {values} COVER_PCT values (< {MIN_VALUES})")
    inv = {
        "state": state,
        "statecd": statecd,
        "archive": path.name,
        "archive_bytes": path.stat().st_size,
        "member": expected_member,
        "member_bytes": info.file_size,
        "rows": rows,
        "cover_pct_blank": blanks,
        "cover_pct_values": values,
        "zero_share": round(hist[0] / values, 6),
        "distinct_values": sum(1 for h in hist if h),
    }
    inv_out.write_text(json.dumps(inv, sort_keys=True) + "\n", encoding="utf-8")
    print(
        f"semantic_ok {state} rows={rows} values={values} blanks={blanks} "
        f"zero_share={inv['zero_share']} distinct={inv['distinct_values']}"
    )


if __name__ == "__main__":
    main()
