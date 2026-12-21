#!/usr/bin/env python3
"""Juno FGM PC 1 SECOND perijove products (JNO-J-3-FGM-CAL-V1.0): label and table decoding.

Used by download.sh (payload checks) and build.py. verify.py deliberately does
not import this module.

CLI:
  fgm.py label <label.lbl> <stem> <perijove> <sts_md5> <table_offset> <rows>
  fgm.py table <file.sts> <label.lbl> <stem> <perijove>
"""
from __future__ import annotations

import re
import sys

ROW_BYTES = 129
BX_START = 40  # 1-based START_BYTE of "BX PLANETOCENTRIC"
BX_BYTES = 12
BX_RE = re.compile(r"-?\d{1,9}\.\d\d")
RANGE_RE = re.compile(r"\d\.")
# Sanity window: the F12.2 field can hold +-99,999,999.99; Jupiter's surface
# field is <~2e6 nT. Anything beyond is not a measurement and is fatal.
ABS_MAX_NT = 5.0e6


class FgmError(Exception):
    pass


def _get(text: str, key: str) -> str:
    m = re.search(r"^\s*" + re.escape(key) + r"\s*=\s*(.+?)\s*$", text, re.M)
    if not m:
        raise FgmError(f"label keyword {key} missing")
    return m.group(1).strip()


def _column(text: str, name: str) -> dict:
    blocks = re.findall(r"OBJECT\s*=\s*COLUMN(.*?)END_OBJECT\s*=\s*COLUMN", text, re.S)
    for block in blocks:
        m = re.search(r'^\s*NAME\s*=\s*"([^"]+)"', block, re.M)
        if m and m.group(1) == name:
            out = {"NAME": name}
            for key in ("COLUMN_NUMBER", "START_BYTE", "BYTES", "FORMAT", "UNIT", "DATA_TYPE"):
                km = re.search(r"^\s*" + key + r"\s*=\s*(.+?)\s*$", block, re.M)
                out[key] = km.group(1).strip().strip('"') if km else None
            return out
    raise FgmError(f"label column {name} missing")


def parse_label(path: str, stem: str, perijove: str) -> dict:
    """Validate one PC 1 SECOND perijove label; return table geometry and checksum."""
    text = open(path, encoding="ascii").read()
    name = stem.rsplit("/", 1)[-1]
    sts = name + ".sts"
    if _get(text, "DATA_SET_ID") != '"JNO-J-3-FGM-CAL-V1.0"':
        raise FgmError("DATA_SET_ID is not JNO-J-3-FGM-CAL-V1.0")
    if _get(text, "STANDARD_DATA_PRODUCT_ID") != '"PC 1 SECOND"':
        raise FgmError("STANDARD_DATA_PRODUCT_ID is not PC 1 SECOND")
    if _get(text, "PRODUCT_ID") != '"' + name[:-4].upper() + '"':
        raise FgmError("PRODUCT_ID does not match the file name")
    if int(_get(text, "ORBIT_NUMBER")) != int(perijove):
        raise FgmError("ORBIT_NUMBER does not match the perijove")
    if "expressed in" not in text or "Planetocentric coordinates." not in text:
        raise FgmError("label DESCRIPTION does not state planetocentric coordinates")
    if not re.search(r"CMD_LINE\s*=\s*.*\s-pc\s", text):
        raise FgmError("processing CMD_LINE lacks the -pc (planetocentric) switch")
    m = re.search(r'^\^TABLE\s*=\s*\("([^"]+)",\s*(\d+)<BYTES>\)', text, re.M)
    if not m or m.group(1) != sts:
        raise FgmError("^TABLE pointer missing or not to the product .sts")
    offset = int(m.group(2))
    m = re.search(r'^\^HEADER\s*=\s*\("([^"]+)",\s*1<BYTES>\)', text, re.M)
    if not m or m.group(1) != sts:
        raise FgmError("^HEADER pointer missing")
    hdr_bytes = int(re.search(r"OBJECT\s*=\s*HEADER\s+BYTES\s*=\s*(\d+)", text).group(1))
    if hdr_bytes != offset - 1:
        raise FgmError("HEADER BYTES does not end at ^TABLE")
    md5 = _get(text, "MD5_CHECKSUM").strip('"')
    if not re.fullmatch(r"[0-9a-f]{32}", md5):
        raise FgmError("MD5_CHECKSUM malformed")
    rows = int(_get(text, "ROWS"))
    if int(_get(text, "ROW_BYTES")) != ROW_BYTES or int(_get(text, "COLUMNS")) != 9:
        raise FgmError("ROW_BYTES/COLUMNS differ from 129/9")
    bx = _column(text, "BX PLANETOCENTRIC")
    if (bx["COLUMN_NUMBER"], bx["START_BYTE"], bx["BYTES"], bx["FORMAT"], bx["UNIT"]) != ("3", str(BX_START), str(BX_BYTES), "F12.2", "NT"):
        raise FgmError(f"BX PLANETOCENTRIC column layout drifted: {bx}")
    return {"offset": offset, "rows": rows, "md5": md5, "file_size": offset - 1 + rows * ROW_BYTES}


def decode_table(sts_path: str, label: dict) -> dict:
    """Decode the ASCII table; return BX values and per-product statistics.

    Rows: exactly ROW_BYTES bytes each, terminated by CR LF, 14 whitespace
    tokens (yr doy hh mm ss ms decimal_day BX BY BZ range X Y Z). BX token 8
    must equal the fixed-width START_BYTE 40 / 12-byte field and match the
    F12.2 lattice. UTC time (integer yr doy hh mm ss ms columns) must strictly increase (gaps allowed, kept as
    gaps). Anything else is fatal; there is no fill value in this product.
    """
    data = open(sts_path, "rb").read()
    if len(data) != label["file_size"]:
        raise FgmError(f"file size {len(data)} != header + ROWS x ROW_BYTES = {label['file_size']}")
    header = data[: label["offset"] - 1].decode("ascii")
    if not re.search(r"CMD_LINE\s*=\s*.*\s-pc\s", header):
        raise FgmError("attached header CMD_LINE lacks -pc")
    off = label["offset"] - 1
    values: list[float] = []
    prev_day = None
    prev_year = None
    gaps = 0
    max_step = 0.0
    ranges: dict[str, int] = {}
    for i in range(label["rows"]):
        row = data[off + i * ROW_BYTES: off + (i + 1) * ROW_BYTES]
        if row[-2:] != b"\r\n":
            raise FgmError(f"row {i} not CR LF terminated")
        text = row.decode("ascii")
        tok = text.split()
        if len(tok) != 14:
            raise FgmError(f"row {i} has {len(tok)} tokens, expected 14")
        if text[BX_START - 1: BX_START - 1 + BX_BYTES].strip() != tok[7]:
            raise FgmError(f"row {i} BX token is not the START_BYTE 40 field")
        if not BX_RE.fullmatch(tok[7]):
            raise FgmError(f"row {i} BX {tok[7]!r} is not F12.2")
        if not RANGE_RE.fullmatch(tok[10]):
            raise FgmError(f"row {i} range code {tok[10]!r} malformed")
        value = float(tok[7])
        if abs(value) > ABS_MAX_NT:
            raise FgmError(f"row {i} BX {value} outside +-{ABS_MAX_NT} nT")
        year = int(tok[0])
        doy, hh, mm, ss, ms = (int(x) for x in tok[1:6])
        # Time from the integer UTC columns: the decimal-day column has rare
        # source inconsistencies (PJ25 row 12988 is ~21 s off its UTC stamp).
        day = ((doy * 24 + hh) * 60 + mm) * 60 + ss + ms / 1000.0
        if prev_day is not None:
            step = day - prev_day
            if year != prev_year:
                raise FgmError(f"row {i} crosses a year boundary")
            if step <= 0.0:
                raise FgmError(f"row {i} time not strictly increasing")
            if step > 1.5:
                gaps += 1
            max_step = max(max_step, step)
        prev_day, prev_year = day, year
        ranges[tok[10]] = ranges.get(tok[10], 0) + 1
        values.append(value)
    first = data[off: off + 30].decode("ascii").split()[:6]
    last = data[off + (label["rows"] - 1) * ROW_BYTES: off + (label["rows"] - 1) * ROW_BYTES + 30].decode("ascii").split()[:6]
    return {
        "values": values,
        "gaps_over_1p5s": gaps,
        "max_step_s": round(max_step, 3),
        "range_codes": dict(sorted(ranges.items())),
        "first_time": " ".join(first),
        "last_time": " ".join(last),
    }


def main(argv: list[str]) -> int:
    try:
        if argv[1] == "label":
            _, _, path, stem, pj, md5, offset, rows = argv
            label = parse_label(path, stem, pj)
            if label["md5"] != md5 or label["offset"] != int(offset) or label["rows"] != int(rows):
                raise FgmError(f"label disagrees with sources.tsv pin: {label}")
            print(label["file_size"])
        elif argv[1] == "table":
            _, _, sts, lbl, stem, pj = argv
            label = parse_label(lbl, stem, pj)
            out = decode_table(sts, label)
            print(f"rows={len(out['values'])} gaps={out['gaps_over_1p5s']} min={min(out['values'])} max={max(out['values'])}")
        else:
            raise FgmError("unknown command")
    except (FgmError, OSError, ValueError, AttributeError) as exc:
        print(f"FATAL {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
