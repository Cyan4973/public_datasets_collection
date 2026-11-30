#!/usr/bin/env python3
"""Semantic check of one downloaded yearly dendrometer zip.

Compares the central directory against the pinned member table (name,
uncompressed size, CRC32, as listed by range requests on 2026-11-30), then
streams every needed member in full so zipfile verifies its CRC32, and checks
the CSV headers and the first 10-minute data row.

Usage: check_zip.py <zip_path> <year>
"""
import re
import sys
import zipfile

PINNED = {
    "2024": {
        "metadata": ("pfynwald_vpdrought_dendrometer_2024/pfynwald_vpdrought_dendrometer_metadata_2024.txt", 29257, 0x601BC9B4),
        "10min": ("pfynwald_vpdrought_dendrometer_2024/pfynwald_vpdrought_dendrometer_10Minutes_2024.txt", 665660491, 0x25BD91E8),
        "1day": ("pfynwald_vpdrought_dendrometer_2024/pfynwald_vpdrought_dendrometer_1Day_2024.txt", 2794891, 0x497D3571),
        "readme": ("pfynwald_vpdrought_dendrometer_2024/envidat_resource_descriptions.md", 1920, 0x2C0ED3E5),
    },
    "2025": {
        "metadata": ("pfynwald_vpdrought_dendrometer_2025/pfynwald_vpdrought_dendrometer_metadata_2025.txt", 28885, 0xD4816B5B),
        "10min": ("pfynwald_vpdrought_dendrometer_2025/pfynwald_vpdrought_dendrometer_10Minutes_2025.txt", 665608349, 0x361342D2),
        "1day": ("pfynwald_vpdrought_dendrometer_2025/pfynwald_vpdrought_dendrometer_1Day_2025.txt", 2814244, 0x0830A92B),
        "readme": ("pfynwald_vpdrought_dendrometer_2025/envidat_resource_descriptions.md", 1920, 0x2C0ED3E5),
    },
}
DATA_HEADER = "messvar_id,variable,aggregation,messtime,messval,unit,valtype,quality_flag"
META_HEADER = ("messvar_id,imp_name,installation_name,variable_id,varname_name,varunit_symbol,"
               "varvpos,scaffold,treatment,tree_id,species,dbh,height,sensor_id")
ROW_RE = re.compile(r"^\d+,[a-z_]+,10min,\d{4}-\d\d-\d\d \d\d:\d\d:\d\d,[-0-9.eE+NA]+,um,[a-z]+,")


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
                if lines[0] != DATA_HEADER or not ROW_RE.match(lines[1]):
                    sys.exit(f"{path}: unexpected 10-min layout: {lines[:2]!r}")
            elif key == "metadata":
                if lines[0] != META_HEADER:
                    sys.exit(f"{path}: unexpected metadata header: {lines[0]!r}")
            print(f"member_ok {name} bytes={usize} crc={crc:08x}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
