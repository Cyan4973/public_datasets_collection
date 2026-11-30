#!/usr/bin/env python3
"""Semantic check of one downloaded yearly sap-flow zip.

Compares the central directory against the pinned member table (name,
uncompressed size, CRC32, read from the zip tails by range requests on
2026-11-30), then streams every needed member in full so zipfile verifies its
CRC32, and checks the CSV headers, the first 10-minute data row, and that the
metadata lists only 'Stem sapflow detail' SFD_Inner/SFD_Outer channels.

Usage: check_zip.py <zip_path> <year>
"""
import csv
import io
import re
import sys
import zipfile

PINNED = {
    "2024": {
        "readme": ("2024/envidat_resource_description.md", 1698, 0xD38C7955),
        "metadata": ("2024/pfynwald_vpdrought_sapflow_metadata_2024.txt", 9798, 0x346D6A2F),
        "10min": ("2024/pfynwald_vpdrought_sapflow_10Minutes_2024.txt", 307098623, 0x7EAD10E5),
    },
    "2025": {
        "readme": ("2025/envidat_resource_description.md", 1698, 0xD38C7955),
        "metadata": ("2025/pfynwald_vpdrought_sapflow_metadata_2025.txt", 10018, 0xB2AAC43A),
        "10min": ("2025/pfynwald_vpdrought_sapflow_10Minutes_2025.txt", 319002410, 0xEDC901E9),
    },
}
PINNED_MESSVARS = {"2024": 88, "2025": 90}
DATA_HEADER = "messvar_id,aggregation,messtime,messval,valtype,quality_flag"
META_HEADER = ("messvar_id,installation_name,variable_id,varname_name,varunit_symbol,varvpos,"
               "scaffold,treatment,tree_id,species,dbh,height,sensor_id,imp_name")
ROW_RE = re.compile(r"^\d+,10 Minutes,\d{4}-\d\d-\d\d \d\d:\d0:00,(NA|-?[0-9.]+(e-?\d+)?),[a-z]+,[a-z]+$")


def main() -> int:
    path, year = sys.argv[1], sys.argv[2]
    pinned = PINNED[year]
    with zipfile.ZipFile(path) as zf:
        infos = {i.filename: i for i in zf.infolist()}
        for key, (name, usize, crc) in pinned.items():
            info = infos.get(name)
            if info is None:
                sys.exit(f"{path}: missing member {name}")
            if info.file_size != usize or info.CRC != crc:
                sys.exit(f"{path}: member {name} changed: size={info.file_size} crc={info.CRC:08x}")
            total = 0
            first = b""
            with zf.open(info) as fh:  # zipfile raises BadZipFile on CRC mismatch at EOF
                while True:
                    chunk = fh.read(1 << 22)
                    if not chunk:
                        break
                    if total < 4096:
                        first += chunk[: 4096 - total]
                    total += len(chunk)
            if total != usize:
                sys.exit(f"{path}: member {name} inflated to {total} != {usize}")
            lines = first.decode("utf-8", "replace").splitlines()
            if key == "10min":
                if lines[0] != DATA_HEADER or not ROW_RE.match(lines[1]) or f",{year}-" not in lines[1]:
                    sys.exit(f"{path}: unexpected 10-min layout: {lines[:2]!r}")
            elif key == "metadata":
                if lines[0] != META_HEADER:
                    sys.exit(f"{path}: unexpected metadata header: {lines[0]!r}")
                with zf.open(info) as raw:
                    rows = list(csv.DictReader(io.TextIOWrapper(raw, encoding="utf-8", newline="")))
                bad = [r["messvar_id"] for r in rows
                       if r["varname_name"] != "Stem sapflow detail" or r["varunit_symbol"] != "cm3/cm2/h"
                       or not re.fullmatch(r"SFD_(Inner|Outer)_\d+", r["imp_name"])]
                if bad or len(rows) != PINNED_MESSVARS[year]:
                    sys.exit(f"{path}: metadata changed: rows={len(rows)} unexpected={bad[:5]}")
            print(f"member_ok {name} bytes={usize} crc={crc:08x}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
