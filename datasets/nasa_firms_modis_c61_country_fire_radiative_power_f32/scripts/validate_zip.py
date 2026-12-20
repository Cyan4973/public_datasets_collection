#!/usr/bin/env python3
"""Semantic validation of one FIRMS MODIS yearly all-countries zip.

Usage: validate_zip.py <zip> <year> <central_entries> <csv_members> <csv_uncompressed_bytes>

Checks the central directory against the pinned counts, the member naming
pattern, the CRC of every member (zipfile.testzip), the exact MODIS header of
every CSV member, and that the first data row of each member carries
instrument "MODIS" and a version string of the form <digits>.<digits>.
Members are allowed to carry a version other than the pinned "6.2" (FIRMS
ships a few small reprocessed members, e.g. 2001 Morocco/Somalia at "6.03");
build.sh excludes those whole members and requires every row of a member to
share its first row's version.
"""
from __future__ import annotations

import io
import re
import sys
import zipfile

EXPECTED_HEADER = (
    "latitude,longitude,brightness,scan,track,acq_date,acq_time,satellite,"
    "instrument,confidence,version,bright_t31,frp,daynight,type"
)
PINNED_VERSION = "6.2"
VERSION_RE = re.compile(r"^[0-9]+\.[0-9]+$")


def main() -> int:
    path, year = sys.argv[1], int(sys.argv[2])
    central_entries, csv_members, csv_unc = (int(v) for v in sys.argv[3:6])
    member_re = re.compile(rf"^modis/{year}/modis_{year}_[A-Za-z0-9_][A-Za-z0-9_-]*\.csv$")
    allowed_other = {f"modis/{year}/", f"modis/{year}/AttributesReadme.txt"}
    with zipfile.ZipFile(path) as zf:
        infos = zf.infolist()
        if len(infos) != central_entries:
            raise SystemExit(f"{path}: central directory has {len(infos)} entries, expected {central_entries}")
        csv_infos = [i for i in infos if i.filename.endswith(".csv")]
        others = {i.filename for i in infos if not i.filename.endswith(".csv")}
        if others != allowed_other:
            raise SystemExit(f"{path}: unexpected non-CSV members {sorted(others ^ allowed_other)}")
        if len(csv_infos) != csv_members:
            raise SystemExit(f"{path}: {len(csv_infos)} CSV members, expected {csv_members}")
        bad = [i.filename for i in csv_infos if not member_re.match(i.filename)]
        if bad:
            raise SystemExit(f"{path}: CSV members outside the modis_{year}_<country>.csv pattern: {bad[:5]}")
        unc = sum(i.file_size for i in csv_infos)
        if unc != csv_unc:
            raise SystemExit(f"{path}: CSV uncompressed total {unc}, expected {csv_unc}")
        broken = zf.testzip()
        if broken is not None:
            raise SystemExit(f"{path}: CRC failure in member {broken}")
        other_version: dict[str, str] = {}
        for info in csv_infos:
            with zf.open(info) as raw:
                text = io.TextIOWrapper(raw, encoding="ascii", newline="")
                header = text.readline().rstrip("\r\n")
                first = text.readline().rstrip("\r\n")
            if header != EXPECTED_HEADER:
                raise SystemExit(f"{path}:{info.filename}: unexpected header {header!r}")
            fields = first.split(",")
            if len(fields) != 15:
                raise SystemExit(f"{path}:{info.filename}: first data row has {len(fields)} fields")
            if fields[8] != "MODIS" or not VERSION_RE.match(fields[10]):
                raise SystemExit(
                    f"{path}:{info.filename}: first row instrument/version {fields[8]!r}/{fields[10]!r}"
                )
            if fields[10] != PINNED_VERSION:
                other_version[info.filename] = fields[10]
            if not fields[5].startswith(f"{year}-"):
                raise SystemExit(f"{path}:{info.filename}: first row acq_date {fields[5]!r} outside {year}")
        pinned = len(csv_infos) - len(other_version)
        if pinned * 2 < len(csv_infos):
            raise SystemExit(f"{path}: only {pinned}/{len(csv_infos)} members carry version {PINNED_VERSION!r}")
        print(f"non_pinned_version_members year={year} count={len(other_version)} {sorted(other_version.items())}")
        readme = zf.read(f"modis/{year}/AttributesReadme.txt").decode("ascii", "replace")
        if "FIRMS" not in readme:
            raise SystemExit(f"{path}: AttributesReadme.txt does not look like the FIRMS attribute readme")
        print(f"readme_open_sharing_statement={'full and open sharing' in readme} year={year}")
    print(f"zip_ok year={year} entries={central_entries} csv_members={csv_members} csv_bytes={csv_unc}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
