#!/usr/bin/env python3
"""Semantic validation of one FIA DataMart {ST}_TREE_GRM_COMPONENT.zip.

Usage: validate_zip.py <zip_path> <state_abbr> <statecd> <inventory_json_out>

Rejects HTML error pages served with HTTP 200, truncated or corrupt ZIPs
(CRC check over every member), unexpected members, a CSV header that lacks
the required columns, rows of the wrong width, STATECD values that do not
belong to the requested state, GROWCFAL_FOREST cells that are not finite
decimals with <= 6 fractional digits, whose repr(float) does not round-trip
the decimal text, or whose magnitude exceeds 10,000 ft3/yr, and tables with
fewer than 1,000 GROWCFAL_FOREST values. A full-header difference from the
pinned 78-column schema is reported (WARN + inventory flag) but not fatal:
columns are always looked up by name. Writes a small JSON inventory.
"""
from __future__ import annotations

import csv
import io
import json
import struct
import sys
import zipfile
from decimal import Decimal, InvalidOperation
from pathlib import Path

FIELD = "GROWCFAL_FOREST"
REQUIRED = ["TRE_CN", "PLT_CN", "STATECD", FIELD, "SUBP_COMPONENT_AL_FOREST", "MICR_COMPONENT_AL_FOREST"]
PINNED_HEADER_FILE = Path(__file__).with_name("pinned_header.txt")
MIN_VALUES = 1000
MAX_DECIMALS = 6
MAX_ABS = 10_000.0


def fail(msg: str) -> None:
    raise SystemExit(f"validate_zip: {msg}")


def main() -> None:
    if len(sys.argv) != 5:
        fail("usage: validate_zip.py <zip> <state> <statecd> <inventory_out>")
    path = Path(sys.argv[1])
    state = sys.argv[2]
    statecd = int(sys.argv[3])
    inv_out = Path(sys.argv[4])
    pinned = PINNED_HEADER_FILE.read_text(encoding="utf-8").strip().split(",")

    with path.open("rb") as fh:
        head = fh.read(512)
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
        member = f"{state}_TREE_GRM_COMPONENT.csv"
        if names != [member]:
            fail(f"{path.name}: expected exactly [{member}], found {names}")
        info = zf.getinfo(member)
        rows = blanks = values = 0
        neg = zeros = f32_exact = 0
        max_dec = 0
        distinct: set[float] = set()
        with zf.open(info) as raw:
            reader = csv.reader(io.TextIOWrapper(raw, encoding="utf-8-sig", newline=""))
            header = next(reader, None)
            if header is None:
                fail(f"{member}: empty CSV")
            header = [h.strip() for h in header]
            missing = [c for c in REQUIRED if c not in header]
            if missing:
                fail(f"{member}: header lacks required columns {missing}")
            header_matches = header == pinned
            if not header_matches:
                print(f"WARN {member}: header differs from pinned schema ({len(header)} columns); columns looked up by name")
            fi = header.index(FIELD)
            si = header.index("STATECD")
            width = len(header)
            for lineno, rec in enumerate(reader, start=2):
                if len(rec) != width:
                    fail(f"{member}:{lineno}: width {len(rec)} != {width}")
                if int(float(rec[si])) != statecd:
                    fail(f"{member}:{lineno}: STATECD {rec[si]} != {statecd}")
                rows += 1
                cell = rec[fi].strip()
                if cell == "":
                    blanks += 1
                    continue
                try:
                    d = Decimal(cell)
                except InvalidOperation:
                    fail(f"{member}:{lineno}: non-numeric {FIELD} {cell!r}")
                if not d.is_finite():
                    fail(f"{member}:{lineno}: non-finite {FIELD} {cell!r}")
                dec = max(0, -d.as_tuple().exponent)
                if dec > MAX_DECIMALS:
                    fail(f"{member}:{lineno}: {FIELD} {cell!r} has {dec} decimals (> {MAX_DECIMALS})")
                max_dec = max(max_dec, dec)
                v = float(cell)
                if Decimal(repr(v)) != d:
                    fail(f"{member}:{lineno}: repr(float) does not round-trip {cell!r}")
                if abs(v) > MAX_ABS:
                    fail(f"{member}:{lineno}: |{FIELD}| {cell!r} > {MAX_ABS}")
                values += 1
                neg += v < 0
                zeros += v == 0
                f32_exact += struct.unpack("<f", struct.pack("<f", v))[0] == v
                distinct.add(v)
    if values < MIN_VALUES:
        fail(f"{member}: only {values} {FIELD} values (< {MIN_VALUES})")
    inv = {
        "state": state,
        "statecd": statecd,
        "archive": path.name,
        "archive_bytes": path.stat().st_size,
        "member": member,
        "member_bytes": info.file_size,
        "header_columns": width,
        "header_matches_pinned": header_matches,
        "rows": rows,
        "blank": blanks,
        "values": values,
        "max_decimals": max_dec,
        "negative_share": round(neg / values, 6),
        "zero_share": round(zeros / values, 6),
        "f32_exact_share": round(f32_exact / values, 6),
        "distinct_values": len(distinct),
    }
    inv_out.write_text(json.dumps(inv, sort_keys=True) + "\n", encoding="utf-8")
    print(
        f"semantic_ok {state} rows={rows} values={values} blanks={blanks} max_dec={max_dec} "
        f"neg={inv['negative_share']} zero={inv['zero_share']} f32_exact={inv['f32_exact_share']} "
        f"distinct={inv['distinct_values']}"
    )


if __name__ == "__main__":
    main()
