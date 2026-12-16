#!/usr/bin/env python3
"""Semantic validation of one downloaded ELS product (used by download.sh).

Usage: validate_product.py <dat> <lbl> <fmt> <product_id> <rows> <size> <md5>

Checks (any failure exits 1):
  - LBL: PRODUCT_ID, FIXED_LENGTH 40-byte records, ROWS == FILE_RECORDS ==
    pinned rows, BINARY table, ^TABLE / ^STRUCTURE names, MD5_CHECKSUM ==
    pinned md5.
  - FMT: column layout identical to els_common.EXPECTED_LAYOUT (DATA =
    8 x MSB_UNSIGNED_INTEGER at bytes 25-40, MISSING_CONSTANT 65535).
  - DAT: size == rows * 40 == pinned size; MD5 == pinned md5.
  - rows: COLLAPSE_FLAG == 3 for >= 95 % of rows; for kept rows (flag 3, no
    65535 in DATA) FIRST/LAST_ENERGY_STEP within 1..63 with first <= last,
    FIRST/LAST_AZIMUTH_VALUE within 1..16 with first <= last, every DATA
    item <= 65504 (FMT VALID_MAXIMUM); at least 50,000 kept rows; all-zero
    kept rows < 50 % (instrument idle); DATA not constant.
"""
from __future__ import annotations

import hashlib
import os
import struct
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import els_common as ec  # noqa: E402


def main() -> int:
    dat, lbl, fmt, pid, rows, size, md5 = sys.argv[1:8]
    rows, size = int(rows), int(size)
    try:
        lab = ec.parse_label(open(lbl, encoding="ascii", errors="replace").read())
        ec.check_label(lab, pid)
        if lab["file_records"] != rows or lab["md5"] != md5:
            raise ValueError(f"label rows/md5 {lab['file_records']}/{lab['md5']} != pinned {rows}/{md5}")
        ec.check_fmt(open(fmt, encoding="ascii", errors="replace").read())
        st = os.stat(dat)
        if st.st_size != size or size != rows * ec.RECORD_BYTES:
            raise ValueError(f"DAT size {st.st_size} != pinned {size} (= rows*40 {rows * 40})")
        h = hashlib.md5()
        with open(dat, "rb") as fh:
            buf = fh.read()
        h.update(buf)
        if h.hexdigest() != md5:
            raise ValueError(f"DAT md5 {h.hexdigest()} != {md5}")
        f3 = kept = zrows = 0
        lo, hi = 65535, 0
        unpack = struct.Struct(">BBHHHHH8H").unpack_from
        for i in range(rows):
            tm, cf, off, fe, le, fa, la, *d = unpack(buf, i * 40 + 12)
            if cf != ec.KEEP_COLLAPSE_FLAG:
                continue
            f3 += 1
            if ec.FILL in d:
                continue
            kept += 1
            if not (1 <= fe <= le <= 63) or not (1 <= fa <= la <= 16):
                raise ValueError(f"row {i}: energy {fe}-{le} azimuth {fa}-{la} out of range")
            m, M = min(d), max(d)
            if M == 0:
                zrows += 1
            if M > 65504:
                raise ValueError(f"row {i}: DATA {M} > VALID_MAXIMUM 65504")
            lo, hi = min(lo, m), max(hi, M)
        if f3 / rows < ec.MIN_FLAG3_SHARE:
            raise ValueError(f"COLLAPSE_FLAG==3 share {f3 / rows:.4f} < {ec.MIN_FLAG3_SHARE}")
        if kept < ec.MIN_ROWS:
            raise ValueError(f"only {kept} kept rows")
        if kept and zrows / kept >= ec.MAX_ZERO_ROW_SHARE:
            raise ValueError(f"all-zero kept rows {zrows}/{kept} >= {ec.MAX_ZERO_ROW_SHARE} (instrument idle)")
        if lo == hi:
            raise ValueError("DATA constant")
    except Exception as e:  # noqa: BLE001
        print(f"INVALID {pid}: {e}")
        return 1
    print(f"valid {pid} rows={rows} flag3={f3} kept={kept} zero_rows={zrows} min={lo} max={hi}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
