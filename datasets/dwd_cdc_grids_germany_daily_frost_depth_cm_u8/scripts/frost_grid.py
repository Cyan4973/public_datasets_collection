"""Parser for DWD CDC grids_germany/daily/frost_depth ESRI ASCII grids (build side).

Rules (shared by download validation and build; verify.sh re-implements them
independently in verify_frost.py):

* Archive: grids_germany_daily_frost_depth_YYYYMM.tgz (gzip tar). Its .asc
  members must be named grids_germany_daily_frost_depth_YYYYMMDD.asc and must
  cover every calendar day of that month exactly once. Non-.asc members are
  not expected; any are listed in the stats and ignored.
* Header: the first six lines must be exactly the keys ncols, nrows,
  xllcorner, yllcorner, cellsize, NODATA_value with the values 654, 866,
  3280414, 5237501, 1000, -9999 (compared numerically). This is the same
  Gauss-Krueger zone 3 1 km grid for every day.
* Body: exactly 866 non-empty rows of exactly 654 whitespace-separated
  tokens, written north to south as in the file. A token must be the literal
  NODATA code '-9999' or a plain decimal integer 0..254 without sign, leading
  zeros or decimal point. Anything else (e.g. '12.5', '-1', '255', '007')
  is fatal.
* Conversion: '-9999' -> 255 (documented missing code, outside Germany),
  integer n -> n (frost depth in cm). One uint8 per cell, row-major, rows in
  file order (first row = northernmost). No cropping, tiling or resampling.
"""
from __future__ import annotations

import calendar
import re
import tarfile
from typing import Iterator

NCOLS, NROWS = 654, 866
CELLS = NCOLS * NROWS
NODATA_TOKEN = b"-9999"
NODATA_U8 = 255
EXPECTED_HEADER = (
    ("ncols", 654.0),
    ("nrows", 866.0),
    ("xllcorner", 3280414.0),
    ("yllcorner", 5237501.0),
    ("cellsize", 1000.0),
    ("NODATA_value", -9999.0),
)
MEMBER_RE = re.compile(r"^grids_germany_daily_frost_depth_(\d{8})\.asc$")
ARCHIVE_RE = re.compile(r"^grids_germany_daily_frost_depth_(\d{4})(\d{2})\.tgz$")

TOKEN_TABLE = {str(i).encode(): i for i in range(0, 255)}
TOKEN_TABLE[NODATA_TOKEN] = NODATA_U8


class GridError(ValueError):
    pass


def expected_days(year: int, month: int) -> list[str]:
    ndays = calendar.monthrange(year, month)[1]
    return [f"{year:04d}{month:02d}{d:02d}" for d in range(1, ndays + 1)]


def split_header(body: bytes) -> tuple[list[tuple[str, str]], list[bytes]]:
    lines = body.split(b"\n")
    if len(lines) < 7:
        raise GridError("fewer than 7 lines")
    header = []
    for raw in lines[:6]:
        parts = raw.split()
        if len(parts) != 2:
            raise GridError(f"bad header line {raw[:60]!r}")
        header.append((parts[0].decode("ascii"), parts[1].decode("ascii")))
    rows = lines[6:]
    while rows and not rows[-1].strip():
        rows.pop()
    return header, rows


def check_header(header: list[tuple[str, str]]) -> None:
    for (key, val), (ekey, evalue) in zip(header, EXPECTED_HEADER):
        if key != ekey:
            raise GridError(f"header key {key!r} != {ekey!r}")
        try:
            num = float(val)
        except ValueError as exc:
            raise GridError(f"header value {key}={val!r} not numeric") from exc
        if num != evalue:
            raise GridError(f"header {key}={val} != expected {evalue}")


def parse_grid(body: bytes) -> bytes:
    """Return the CELLS uint8 values of one grid, or raise GridError."""
    header, rows = split_header(body)
    check_header(header)
    if len(rows) != NROWS:
        raise GridError(f"{len(rows)} data rows != {NROWS}")
    out = bytearray()
    lookup = TOKEN_TABLE.__getitem__
    for r, row in enumerate(rows):
        tokens = row.split()
        if len(tokens) != NCOLS:
            raise GridError(f"row {r}: {len(tokens)} tokens != {NCOLS}")
        try:
            out += bytes(map(lookup, tokens))
        except KeyError:
            bad = next(t for t in tokens if t not in TOKEN_TABLE)
            raise GridError(f"row {r}: invalid token {bad[:20]!r} (must be -9999 or integer 0..254)") from None
    if len(out) != CELLS:
        raise GridError(f"{len(out)} cells != {CELLS}")
    return bytes(out)


def iter_archive(path: str, year: int, month: int, *, parse: bool = True) -> Iterator[tuple[str, str, int, bytes]]:
    """Yield (date, member_name, member_size, payload) in date order.

    payload is the uint8 grid when parse=True, else the raw member bytes.
    Raises GridError if the member set is not exactly the month's days.
    """
    members: dict[str, tuple[str, bytes]] = {}
    extra: list[str] = []
    with tarfile.open(path, mode="r:gz") as tf:
        for info in tf:
            base = info.name.rsplit("/", 1)[-1]
            if not info.isfile():
                continue
            m = MEMBER_RE.match(base)
            if not m:
                extra.append(info.name)
                continue
            date = m.group(1)
            if date in members:
                raise GridError(f"{path}: duplicate member for {date}")
            fh = tf.extractfile(info)
            assert fh is not None
            members[date] = (info.name, fh.read())
    want = expected_days(year, month)
    if sorted(members) != want:
        missing = sorted(set(want) - set(members))
        surplus = sorted(set(members) - set(want))
        raise GridError(f"{path}: member days mismatch missing={missing} surplus={surplus}")
    if extra:
        print(f"note: {path}: ignoring non-grid members {extra}")
    for date in want:
        name, raw = members[date]
        try:
            payload = parse_grid(raw) if parse else raw
        except GridError as exc:
            raise GridError(f"{name}: {exc}") from None
        yield date, name, len(raw), payload
