#!/usr/bin/env python3
"""Semantic check of one downloaded AM Bench 2022 EMsoft .ctf section file.

Usage: check_ctf_header.py <path> <section>

Rejects the file unless the header is the pinned EMsoft 5.0 dictionary-
indexing export (750 x 750 grid, 1.0 um step, single Ni FCC phase, space
group 225), the column line is exactly
Phase X Y Bands Error Euler1 Euler2 Euler3 MAD BC BS, the first data row is
the grid origin (X=0, Y=0) and the last data row is the far corner
(X=749, Y=749). Reads only the head and tail of the file.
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
COLUMNS = ["Phase", "X", "Y", "Bands", "Error", "Euler1", "Euler2", "Euler3", "MAD", "BC", "BS"]


def fail(msg: str) -> None:
    raise SystemExit(f"CTF CHECK FAIL: {msg}")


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
    if not lines[1].startswith("EMsoft v. 5_0_20220217_"):
        fail(f"{name}: second line {lines[1]!r} is not the pinned EMsoft 5.0 export")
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
    first = lines[col_at + 1].split("\t")
    if len(first) != 11 or first[1] != "0.0" or first[2] != "0.0":
        fail(f"{name}: first data row {first!r} is not the grid origin")
    tlines = [t for t in tail.decode("latin-1").split("\r\n") if t]
    last = tlines[-1].split("\t")
    if not tail.endswith(b"\r\n") or len(last) != 11 or last[1] != "749.0" or last[2] != "749.0":
        fail(f"{name}: last data row {last!r} is not the (749, 749) grid corner")
    print(f"ctf_header_ok section={section} bytes={size} grid=750x750 step=1.0 phase=Ni/225 columns=11")
    return 0


if __name__ == "__main__":
    sys.exit(main())
