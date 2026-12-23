#!/usr/bin/env python3
"""Semantic validation of one Huawei Public Cloud Trace 2025 cold-start zip.

Usage: validate_zip.py <zip> <region> <expected_size> <expected_cd_sha256>

Rejects HTML interstitials, quota pages, truncated or substituted payloads:
checks the byte size, the zip local-header magic, the end-of-central-directory
record (32 entries, ending exactly at EOF), the SHA-256 of the central
directory (which pins every member name, size and CRC-32), the member layout
(one directory entry <region>/ plus <region>/day_00.csv .. day_30.csv), the
CRC-32 of every inflated member (zipfile checks it when a member is read to
EOF) and the exact CSV header of every member. Prints a one-line summary.
"""
import hashlib
import re
import struct
import sys
import zipfile
from pathlib import Path

EXPECTED_HEADER = (
    "day,time,clusterName,funcName,userID,requestID,totalCost_cold_start,"
    "podAllocationCost,deployCodeCost,deployDependencyCost,schedulingCost,podID"
)
EXPECTED_ENTRIES = 32
EXPECTED_DAYS = list(range(31))


def fail(message: str) -> None:
    raise SystemExit(f"validate_zip: {message}")


def main() -> None:
    path = Path(sys.argv[1])
    region = sys.argv[2]
    expected_size = int(sys.argv[3])
    expected_cd_sha = sys.argv[4]
    if not re.fullmatch(r"R[1-5]", region):
        fail(f"bad region {region!r}")
    size = path.stat().st_size
    if size != expected_size:
        fail(f"{path.name}: size {size} != {expected_size}")
    with path.open("rb") as fh:
        if fh.read(4) != b"PK\x03\x04":
            fail(f"{path.name}: missing zip local-header magic (HTML interstitial or quota page?)")
        fh.seek(size - 22)
        eocd = fh.read(22)
        if eocd[:4] != b"PK\x05\x06":
            fail(f"{path.name}: end-of-central-directory record not at file end")
        _sig, _d, _cd, n_disk, n_total, cd_size, cd_off, _cl = struct.unpack("<4s4H2LH", eocd)
        if n_disk != EXPECTED_ENTRIES or n_total != EXPECTED_ENTRIES:
            fail(f"{path.name}: EOCD lists {n_total} entries, expected {EXPECTED_ENTRIES}")
        if cd_off + cd_size + 22 != size:
            fail(f"{path.name}: central directory does not end at EOCD")
        fh.seek(cd_off)
        cd_sha = hashlib.sha256(fh.read(cd_size)).hexdigest()
    if cd_sha != expected_cd_sha:
        fail(f"{path.name}: central directory sha256 {cd_sha} != {expected_cd_sha}")

    member_re = re.compile(rf"^{region}/day_(\d{{2}})\.csv$")
    days = []
    rows = 0
    uncompressed = 0
    with zipfile.ZipFile(path) as zf:
        infos = zf.infolist()
        dirs = [i.filename for i in infos if i.is_dir()]
        if dirs != [f"{region}/"]:
            fail(f"{path.name}: unexpected directory entries {dirs}")
        for info in infos:
            if info.is_dir():
                continue
            match = member_re.match(info.filename)
            if not match:
                fail(f"{path.name}: unexpected member {info.filename!r}")
            days.append(int(match.group(1)))
            uncompressed += info.file_size
            with zf.open(info) as member:
                header = member.readline().decode("utf-8").rstrip("\r\n")
                if header != EXPECTED_HEADER:
                    fail(f"{info.filename}: unexpected header {header[:160]!r}")
                while True:
                    chunk = member.read(1 << 22)
                    if not chunk:
                        break
                    rows += chunk.count(b"\n")
    if sorted(days) != EXPECTED_DAYS:
        fail(f"{path.name}: day members {sorted(days)} != day_00..day_30")
    print(
        f"validated_zip={path.name} region={region} bytes={size} day_members={len(days)} "
        f"uncompressed={uncompressed} data_lines={rows} cd_sha256={cd_sha}"
    )


if __name__ == "__main__":
    main()
