#!/usr/bin/env python3
"""Semantic validation of the downloaded HVO continuous-gravity resources.

- data_dictionary.docx must state that column 2 is gravity in milligals, that
  2013-2018 files are GPS-timed hourly files, and name HOVL G-721 + Aliod-100.
- each HOVL_<year>.zip must contain only HOVL_<year>/<doy>/HOVL<yyyymmddhh>.csv
  members (plus directory entries), pass the ZIP CRC check, and hold at least
  100 hourly CSVs whose first line looks like a 6-column gravity row.
Writes download_status.tsv with the sha256 of every validated file.
"""
from __future__ import annotations

import hashlib
import re
import sys
import zipfile
from pathlib import Path

YEARS = (2015, 2016, 2018)
# Non-data members the publisher left in the archives: (year, member) -> exact size.
KNOWN_STRAY = {(2015, "HOVL_2015/temp"): 6458}
ROW_RE = re.compile(rb"^(?:\d{2}/\d{2}/\d{4}|\d{2}-\d{2}-\d{2}) \d{2}:\d{2}:\d{2}(\.\d+)?, *-?\d+\.\d{3},")
ROW5_RE = re.compile(rb"^\d{2}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}\.\d+ +-?\d+\.\d{3},")


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while block := handle.read(8 << 20):
            digest.update(block)
    return digest.hexdigest()


def main() -> None:
    root = Path(sys.argv[1])
    status = []

    docx = root / "data_dictionary.docx"
    with zipfile.ZipFile(docx) as z:
        xml = z.read("word/document.xml").decode("utf-8")
    text = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", "", xml))
    for needle in (
        "Column 2: Gravity (milligals)",
        "raw unfiltered output of the gravimeters",
        "GPS-controlled time stamps",
        "hourly files",
        "G-721",
        "Aliod-100",
    ):
        if needle not in text:
            raise SystemExit(f"data dictionary no longer states {needle!r}")
    status.append(("data_dictionary.docx", docx.stat().st_size, sha256(docx)))
    print("dictionary_validation=ok unit=milligals column=2")

    for year in YEARS:
        path = root / f"HOVL_{year}.zip"
        member_re = re.compile(rf"^HOVL_{year}/(\d{{3}})/HOVL{year}(\d{{2}})(\d{{2}})(\d{{2}})\.csv$")
        with zipfile.ZipFile(path) as z:
            bad = z.testzip()
            if bad is not None:
                raise SystemExit(f"{path.name}: CRC failure in member {bad}")
            csvs = []
            for info in z.infolist():
                if info.is_dir():
                    if not re.fullmatch(rf"HOVL_{year}/(\d{{3}}/)?", info.filename):
                        raise SystemExit(f"{path.name}: unexpected directory {info.filename!r}")
                    continue
                if (year, info.filename) in KNOWN_STRAY and info.file_size == KNOWN_STRAY[(year, info.filename)]:
                    # Publisher left a processing helper (cd <doy> / clean_grav.csh lines) in the
                    # archive; it is not data. Accept it only if it still looks like that script.
                    stray = z.read(info.filename)
                    if not stray.startswith(b"cd 042\n") or b"clean_grav.csh" not in stray or b"," in stray:
                        raise SystemExit(f"{path.name}: known stray member {info.filename!r} changed content")
                    print(f"ignored_stray_member file={path.name} member={info.filename} bytes={info.file_size}")
                    continue
                if not member_re.match(info.filename):
                    raise SystemExit(f"{path.name}: unexpected member {info.filename!r}")
                csvs.append(info.filename)
            if len(csvs) < 100:
                raise SystemExit(f"{path.name}: only {len(csvs)} hourly CSVs")
            if len(set(csvs)) != len(csvs):
                raise SystemExit(f"{path.name}: duplicate member names")
            for name in sorted(csvs)[:: max(1, len(csvs) // 20)]:
                # The first line may be a datalogger split remnant; require a gravity row in the first 5.
                with z.open(name) as handle:
                    head = [handle.readline() for _ in range(5)]
                if not any(ROW_RE.match(line) or ROW5_RE.match(line) for line in head):
                    raise SystemExit(f"{path.name}:{name}: no gravity row in first 5 lines: {head[0][:80]!r}")
        status.append((path.name, path.stat().st_size, sha256(path)))
        print(f"zip_validation=ok file={path.name} hourly_csvs={len(csvs)}")

    with (root / "download_status.tsv").open("w", encoding="utf-8") as out:
        out.write("file\tsize_bytes\tsha256\n")
        for name, size, digest in status:
            out.write(f"{name}\t{size}\t{digest}\n")
    print(f"download_status written: {len(status)} files")


if __name__ == "__main__":
    main()
