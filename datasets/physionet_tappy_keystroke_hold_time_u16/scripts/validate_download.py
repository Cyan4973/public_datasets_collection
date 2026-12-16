#!/usr/bin/env python3
"""Semantic validation of the downloaded Tappy Archived-Data.zip.

Checks (beyond the sha256 pin done in download.sh): the ZIP opens, has the
pinned 622 'Tappy Data/<KEY>_<YYMM>.txt' members and uncompressed total,
every member passes its CRC-32, and a reference member parses as the
documented keystroke layout (>= 99% valid lines, plausible hold range).
Writes download_inventory.json.
"""
from __future__ import annotations

import argparse
import json
import sys
import zipfile
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))

from tappy_common import (  # noqa: E402
    MEMBER_RE,
    SHA256SUMS_SHA256,
    ZIP_FILE_MEMBERS,
    ZIP_NAME,
    ZIP_SHA256,
    ZIP_SIZE,
    ZIP_UNCOMPRESSED_TOTAL,
    parse_member,
    sha256_file,
)

REFERENCE_MEMBER = "Tappy Data/0EA27ICBLF_1607.txt"


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--download-dir", type=Path, required=True)
    args = parser.parse_args()
    ddir: Path = args.download_dir
    zip_path = ddir / ZIP_NAME
    if zip_path.stat().st_size != ZIP_SIZE or sha256_file(zip_path) != ZIP_SHA256:
        raise SystemExit("Archived-Data.zip size/sha256 mismatch")
    if sha256_file(ddir / "SHA256SUMS.txt") != SHA256SUMS_SHA256:
        raise SystemExit("SHA256SUMS.txt sha256 mismatch")
    with zipfile.ZipFile(zip_path) as zf:
        bad = zf.testzip()
        if bad is not None:
            raise SystemExit(f"CRC failure in member {bad}")
        infos = [i for i in zf.infolist() if not i.is_dir()]
        if len(infos) != ZIP_FILE_MEMBERS:
            raise SystemExit(f"{len(infos)} file members != {ZIP_FILE_MEMBERS}")
        for info in infos:
            if not MEMBER_RE.match(info.filename):
                raise SystemExit(f"unexpected member {info.filename!r}")
        total = sum(i.file_size for i in infos)
        if total != ZIP_UNCOMPRESSED_TOTAL:
            raise SystemExit(f"uncompressed total {total} != {ZIP_UNCOMPRESSED_TOTAL}")
        data = zf.read(REFERENCE_MEMBER)
    m = MEMBER_RE.match(REFERENCE_MEMBER)
    holds, drops = parse_member(data, m.group(1), m.group(2))
    dropped = sum(v for k, v in drops.items() if k != "empty_line")
    if len(holds) < 100000 or dropped > 0.01 * (len(holds) + dropped):
        raise SystemExit(f"reference member does not parse as Tappy keystrokes: kept={len(holds)} dropped={dropped}")
    med = sorted(holds)[len(holds) // 2]
    if not 300 <= med <= 3000:
        raise SystemExit(f"reference member median hold {med / 10} ms implausible")
    inventory = {
        "zip": ZIP_NAME,
        "zip_size": ZIP_SIZE,
        "zip_sha256": ZIP_SHA256,
        "file_members": len(infos),
        "uncompressed_total": total,
        "reference_member": REFERENCE_MEMBER,
        "reference_valid_keystrokes": len(holds),
        "reference_dropped_lines": dropped,
        "reference_median_hold_tenth_ms": med,
    }
    (ddir / "download_inventory.json").write_text(json.dumps(inventory, indent=1) + "\n", encoding="utf-8")
    print(json.dumps(inventory))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
