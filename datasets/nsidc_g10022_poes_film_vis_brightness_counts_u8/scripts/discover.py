#!/usr/bin/env python3
"""Re-derive selection.tsv from the live G10022 listings (documentation tool).

Not run by download.sh.  Network I/O is done with curl (metadata only):

1. fetch the root listing and every month listing of
   https://noaadata.apps.nsidc.org/NOAA/G10022/ (136 small HTML pages);
2. keep files named poes.ESSA-{3,5,7,9}.film.north.VIS.YYYY.MM.DD.nc
   (1,623 files, 60 months between 1966-12 and 1972-11);
3. range-fetch the first 32 KiB of each candidate -- all object headers of
   these files sit below ~24 KiB -- and read the (1, ny, nx) dataspace of the
   raw-scan variables (vis_brightness_raw and flag_raw share it; every other
   rank-3 variable is the fixed 2600x2600 remapped grid).  Stage 1 probes days
   13..17 of every month; stage 2 probes every remaining day of the months in
   which stage 1 found no qualifying file;
4. a file qualifies when min(ny, nx) >= 2400 (high-resolution film scan; the
   ~1340 px and ~580 px scans are a different digitizing regime);
5. per month keep the qualifying file closest to day 15 (ties: earlier day,
   then satellite name).  Stage 1 covers every day within distance 2 of the
   15th, so the two-stage probe yields the same choice as probing everything.

Authoring run (2026-12-22) probed 652 headers (stages 1+2 plus days 01..05,
which do not change the result) and produced the committed selection.tsv
(sha256 column added afterwards).  Usage:

    python3 -I scripts/discover.py --work /tmp/autocollect/g10022_discover --out /tmp/selection.tsv
"""
from __future__ import annotations

import argparse
import re
import subprocess
import sys
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
import h5lite  # noqa: E402

BASE = "https://noaadata.apps.nsidc.org/NOAA/G10022"
NAME_RE = re.compile(r"^poes\.(ESSA-[3579])\.film\.north\.VIS\.(\d{4})\.(\d\d)\.(\d\d)\.nc$")
ROW_RE = re.compile(r'<a href="([^"/]+)">[^<]*</a>[ ]+\S+ \S+[ ]+(\d+)')
HEAD = 32768
MIN_DIM = 2400


def curl(url: str, out: Path, byte_range: str | None = None) -> None:
    if out.exists() and out.stat().st_size:
        return
    cmd = ["curl", "--fail", "--silent", "--show-error", "--location", "--retry", "3", "--max-time", "120", "-o", str(out)]
    if byte_range:
        cmd += ["--range", byte_range]
    subprocess.run(cmd + [url], check=True)


class Lenient(h5lite.H5File):
    """Only blocks fully inside the fetched head are checksum-verified."""

    def _checksum(self, start: int, end: int, what: str) -> None:
        if end + 4 <= HEAD:
            super()._checksum(start, end, what)


def raw_dims(head: bytes, size: int) -> tuple[int, int]:
    buf = bytearray(size)
    buf[:len(head)] = head
    f = Lenient(bytes(buf))
    shapes = set()
    pos = 0
    while (pos := head.find(b"OHDR", pos + 1)) >= 0:
        try:
            msgs = f.messages(pos)
        except (h5lite.H5Error, IndexError, ValueError):
            continue
        spaces = [p for kind, _flags, p in msgs if kind == h5lite.MSG_DATASPACE]
        if spaces:
            shape = h5lite.decode_dataspace(spaces[0])
            if len(shape) == 3 and shape != (1, 2600, 2600):
                shapes.add(shape)
    if len(shapes) != 1:
        raise SystemExit(f"ambiguous raw-scan dataspaces {shapes}")
    _t, ny, nx = shapes.pop()
    return ny, nx


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--work", required=True)
    ap.add_argument("--out", required=True)
    args = ap.parse_args()
    work = Path(args.work)
    (work / "listings").mkdir(parents=True, exist_ok=True)
    (work / "heads").mkdir(parents=True, exist_ok=True)
    curl(BASE + "/", work / "root.html")
    months = re.findall(r'href="(\d{4}_\d\d)/"', (work / "root.html").read_text())
    files: dict[str, list[tuple[int, str, str, int]]] = {}
    for month in months:
        page = work / "listings" / f"{month}.html"
        curl(f"{BASE}/{month}/", page)
        for name, size in ROW_RE.findall(page.read_text()):
            m = NAME_RE.match(name)
            if m:
                files.setdefault(month, []).append((int(m.group(4)), m.group(1), name, int(size)))

    def dims(month: str, name: str, size: int) -> tuple[int, int]:
        head = work / "heads" / name
        curl(f"{BASE}/{month}/{name}", head, f"0-{HEAD - 1}")
        return raw_dims(head.read_bytes(), size)

    rows = []
    for month in sorted(files):
        qualifying = []
        for stage in (lambda d: 13 <= d <= 17, lambda d: not 13 <= d <= 17):
            for day, sat, name, size in sorted(files[month]):
                if stage(day):
                    ny, nx = dims(month, name, size)
                    if min(ny, nx) >= MIN_DIM:
                        qualifying.append((abs(day - 15), day, sat, name, size, ny, nx))
            if qualifying:
                break
        if qualifying:
            _d, _day, _sat, name, size, ny, nx = min(qualifying)
            rows.append(f"{month}\t{name}\t{size}\t{ny}\t{nx}\t")
        print(f"{month}: {len(files[month])} files, selected {rows[-1].split(chr(9))[1] if qualifying else 'none'}")
    Path(args.out).write_text("month\tfilename\tsize_bytes\tny\tnx\tsha256\n" + "\n".join(rows) + "\n")
    print(f"wrote {len(rows)} rows to {args.out}")


if __name__ == "__main__":
    main()
