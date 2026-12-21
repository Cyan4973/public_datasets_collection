#!/usr/bin/env python3
"""Semantic check of one downloaded AM Bench 2022 IN625 EMsoft .ctf section file.

Usage: check_ctf_header.py <path> <section>

Rejects the file unless
  * line 2 is the pinned EMsoft 5.0 export banner and declares 'BC=OSM'
    (the CHANNEL5 BC column carries the EMsoft orientation similarity map),
  * the header is the pinned dictionary-indexing grid (Author, JobMode Grid,
    XCells=YCells=750, XStep=YStep=1.0000, one Ni phase in space group 225),
  * the column line is exactly Phase X Y Bands Error Euler1 Euler2 Euler3 MAD BC BS,
  * the first data row is labelled (0, 0) and the last (749, 749), each with
    11 tab fields and an integer BC in 0..255.
Reads only the head and tail of the file.
"""
from __future__ import annotations

import os
import sys

EXPECT = {
    "Author": "Edwin Schwalbach",
    "JobMode": "Grid",
    "XCells": "750",
    "YCells": "750",
    "XStep": "1.0000",
    "YStep": "1.0000",
    "Phases": "1",
}
BANNER = "EMsoft v. 5_0_20220217_; BANDS=pattern index, MAD=CI, BC=OSM, BS=IQ"
COLUMNS = ["Phase", "X", "Y", "Bands", "Error", "Euler1", "Euler2", "Euler3", "MAD", "BC", "BS"]


def fail(msg: str) -> None:
    raise SystemExit(f"CTF CHECK FAIL: {msg}")


def check_row(name: str, cells: list[str], x: str, y: str, where: str) -> None:
    if len(cells) != 11 or cells[1] != x or cells[2] != y:
        fail(f"{name}: {where} data row {cells!r} is not labelled ({x}, {y}) with 11 fields")
    if not cells[9].isdigit() or not (0 <= int(cells[9]) <= 255):
        fail(f"{name}: {where} data row BC={cells[9]!r} is not an integer in 0..255")


def main() -> int:
    path, section = sys.argv[1], int(sys.argv[2])
    name = os.path.basename(path)
    with open(path, "rb") as fh:
        head = fh.read(8192)
        size = fh.seek(0, os.SEEK_END)
        fh.seek(max(0, size - 4096))
        tail = fh.read()
    lines = head.decode("latin-1").split("\r\n")
    if lines[0] != "Channel Text File":
        fail(f"{name}: first line {lines[0]!r}")
    if lines[1] != BANNER:
        fail(f"{name}: banner {lines[1]!r} is not the pinned EMsoft 5.0 'BC=OSM' export")
    hdr: dict[str, str] = {}
    col_at = None
    for i, line in enumerate(lines[2:40], start=2):
        cells = line.split("\t")
        if cells == COLUMNS:
            col_at = i
            break
        if cells[0] == "Phase":
            fail(f"{name}: unexpected column line {cells!r}")
        if len(cells) >= 2:
            hdr.setdefault(cells[0].strip(), cells[1].strip())
        if len(cells) == 5 and cells[2] == "Ni":
            hdr["@phase"] = line
    if col_at is None:
        fail(f"{name}: column line {COLUMNS} not found")
    for k, v in EXPECT.items():
        if hdr.get(k) != v:
            fail(f"{name}: header {k}={hdr.get(k)!r}, expected {v!r}")
    phase = hdr.get("@phase", "").split("\t")
    if len(phase) != 5 or phase[2] != "Ni" or phase[4] != "225":
        fail(f"{name}: phase line {hdr.get('@phase')!r} is not Ni / space group 225")
    check_row(name, lines[col_at + 1].split("\t"), "0.0", "0.0", "first")
    if not tail.endswith(b"\r\n"):
        fail(f"{name}: file does not end with CRLF")
    tlines = [t for t in tail.decode("latin-1").split("\r\n") if t]
    check_row(name, tlines[-1].split("\t"), "749.0", "749.0", "last")
    print(f"ctf_header_ok section={section} bytes={size} banner=BC=OSM grid=750x750 step=1.0 phase=Ni/225 columns=11")
    return 0


if __name__ == "__main__":
    sys.exit(main())
