"""Pure-stdlib helpers for the gnomAD v2.1 exomes coverage.summary TSV (BGZF).

Two independent decode paths are provided on purpose:

* ``build_tracks`` (used by build.sh) streams the file through Python's
  ``gzip`` module (multi-member reader) and splits rows with ``bytes.split``.
* ``verify_tracks`` (used by verify.sh) walks the BGZF blocks itself with raw
  ``zlib`` inflate, checks every block's CRC32/ISIZE, and parses rows with a
  compiled regular expression.

Both return/emit per-chromosome uint8 median tracks plus contiguous-run
tables (start position, run length) and must agree byte for byte.
"""
from __future__ import annotations

import array
import gzip
import re
import struct
import sys
import zlib

HEADER = ("chrom\tpos\tmean\tmedian\tover_1\tover_5\tover_10\tover_15\t"
          "over_20\tover_25\tover_30\tover_50\tover_100")
N_COLS = 13
AUTOSOMES = [str(i) for i in range(1, 23)]
FILE_ORDER = AUTOSOMES + ["X", "Y", "MT"]
MEDIAN_MAX = 100
BGZF_EOF = bytes.fromhex("1f8b08040000000000ff0600424302001b0003000000000000000000")


class FormatError(Exception):
    pass


def check_header_bytes(first_line: bytes) -> None:
    got = first_line.rstrip(b"\r\n").decode("ascii", "replace")
    if got != HEADER:
        raise FormatError(f"unexpected header: {got!r}")


class _Track:
    __slots__ = ("chrom", "values", "runs", "prev_pos", "run_start", "run_len",
                 "first_pos", "last_pos")

    def __init__(self, chrom: str):
        self.chrom = chrom
        self.values = bytearray()
        self.runs = array.array("I")
        self.prev_pos = -1
        self.run_start = -1
        self.run_len = 0
        self.first_pos = None
        self.last_pos = None

    def add(self, pos: int, med: int) -> None:
        if pos <= self.prev_pos:
            raise FormatError(f"chrom {self.chrom}: position {pos} not strictly increasing after {self.prev_pos}")
        if pos == self.prev_pos + 1 and self.run_len:
            self.run_len += 1
        else:
            if self.run_len:
                self.runs.append(self.run_start)
                self.runs.append(self.run_len)
            self.run_start = pos
            self.run_len = 1
        if self.first_pos is None:
            self.first_pos = pos
        self.last_pos = pos
        self.prev_pos = pos
        self.values.append(med)

    def close(self) -> None:
        if self.run_len:
            self.runs.append(self.run_start)
            self.runs.append(self.run_len)
            self.run_len = 0


class _Collector:
    """Tracks chromosome order; keeps autosome tracks, counts other rows."""

    def __init__(self):
        self.order: list[str] = []
        self.tracks: dict[str, _Track] = {}
        self.other_rows: dict[str, int] = {}
        self.cur: _Track | None = None
        self.cur_chrom: str | None = None
        self.other_prev = -1

    def switch(self, chrom: str) -> None:
        if self.cur is not None:
            self.cur.close()
        if chrom in self.order:
            raise FormatError(f"chromosome {chrom} appears in more than one block of rows")
        self.order.append(chrom)
        if self.order != FILE_ORDER[:len(self.order)]:
            raise FormatError(f"unexpected chromosome order {self.order}, expected prefix of {FILE_ORDER}")
        self.cur_chrom = chrom
        self.other_prev = -1
        if chrom in AUTOSOMES:
            self.cur = _Track(chrom)
            self.tracks[chrom] = self.cur
        else:
            self.cur = None
            self.other_rows[chrom] = 0

    def finish(self) -> None:
        if self.cur is not None:
            self.cur.close()
        if self.order != FILE_ORDER:
            raise FormatError(f"incomplete file: chromosome order {self.order} != {FILE_ORDER}")


def _parse_median(tok: bytes, where: str) -> int:
    if not tok.isdigit():
        raise FormatError(f"{where}: non-integer median {tok!r}")
    v = int(tok)
    if v > MEDIAN_MAX:
        raise FormatError(f"{where}: median {v} outside 0..{MEDIAN_MAX}")
    return v


def build_tracks(path: str) -> _Collector:
    """Decode path A: gzip multi-member stream + bytes.split."""
    col = _Collector()
    with gzip.open(path, "rb") as fh:
        check_header_bytes(fh.readline())
        n = 0
        for line in fh:
            n += 1
            parts = line.rstrip(b"\n").split(b"\t")
            if len(parts) != N_COLS:
                raise FormatError(f"row {n}: {len(parts)} columns")
            chrom = parts[0].decode("ascii")
            if chrom != col.cur_chrom:
                col.switch(chrom)
            if not parts[1].isdigit():
                raise FormatError(f"row {n}: bad pos {parts[1]!r}")
            pos = int(parts[1])
            med = _parse_median(parts[3], f"row {n} {chrom}:{pos}")
            float(parts[2])  # mean must be numeric (not emitted)
            tr = col.cur
            if tr is not None:
                tr.add(pos, med)
            else:
                if pos <= col.other_prev:
                    raise FormatError(f"chrom {chrom}: position {pos} not strictly increasing")
                col.other_prev = pos
                col.other_rows[chrom] += 1
    col.finish()
    return col


# ---------------------------------------------------------------- verify path

def iter_bgzf_blocks(path: str):
    """Yield decompressed BGZF block payloads, checking CRC32 and ISIZE."""
    with open(path, "rb") as fh:
        off = 0
        last_empty = False
        while True:
            hdr = fh.read(18)
            if not hdr:
                break
            if len(hdr) < 18 or hdr[:4] != b"\x1f\x8b\x08\x04":
                raise FormatError(f"bad BGZF header at offset {off}")
            xlen = struct.unpack("<H", hdr[10:12])[0]
            if xlen != 6 or hdr[12:14] != b"BC":
                raise FormatError(f"unexpected BGZF extra field at offset {off}")
            bsize = struct.unpack("<H", hdr[16:18])[0] + 1
            rest = fh.read(bsize - 18)
            if len(rest) != bsize - 18:
                raise FormatError(f"truncated BGZF block at offset {off}")
            cdata = rest[:-8]
            crc, isize = struct.unpack("<II", rest[-8:])
            data = zlib.decompress(cdata, -15)
            if len(data) != isize or (zlib.crc32(data) & 0xFFFFFFFF) != crc:
                raise FormatError(f"BGZF CRC/ISIZE mismatch at offset {off}")
            last_empty = (isize == 0)
            off += bsize
            yield data
        if not last_empty:
            raise FormatError("missing BGZF EOF block")


ROW_RE = re.compile(rb"^([0-9XYMT]+)\t([0-9]+)\t([^\t]+)\t([0-9]+)(?:\t[^\t]+){9}$")


def iter_lines(path: str):
    tail = b""
    for data in iter_bgzf_blocks(path):
        if not data:
            continue
        buf = tail + data
        lines = buf.split(b"\n")
        tail = lines.pop()
        yield from lines
    if tail:
        yield tail


def verify_tracks(path: str) -> _Collector:
    """Decode path B: own BGZF block walker + regex row parser."""
    col = _Collector()
    it = iter_lines(path)
    check_header_bytes(next(it))
    match = ROW_RE.match
    n = 0
    for line in it:
        n += 1
        m = match(line)
        if m is None:
            raise FormatError(f"row {n}: malformed {line[:80]!r}")
        chrom = m.group(1).decode("ascii")
        if chrom != col.cur_chrom:
            col.switch(chrom)
        pos = int(m.group(2))
        med = int(m.group(4))
        if med > MEDIAN_MAX:
            raise FormatError(f"row {n}: median {med} outside 0..{MEDIAN_MAX}")
        tr = col.cur
        if tr is not None:
            tr.add(pos, med)
        else:
            if pos <= col.other_prev:
                raise FormatError(f"chrom {chrom}: position {pos} not strictly increasing")
            col.other_prev = pos
            col.other_rows[chrom] += 1
    col.finish()
    return col


def check_download(path: str) -> None:
    """Header line, EOF marker and first-row sanity for download.sh."""
    with open(path, "rb") as fh:
        fh.seek(-28, 2)
        if fh.read(28) != BGZF_EOF:
            raise FormatError("file does not end with the BGZF EOF block")
    with gzip.open(path, "rb") as fh:
        check_header_bytes(fh.readline())
        first = fh.readline().rstrip(b"\n").split(b"\t")
        if len(first) != N_COLS or first[0] != b"1":
            raise FormatError(f"unexpected first row {first!r}")


if __name__ == "__main__":
    cmd = sys.argv[1]
    if cmd == "check-download":
        check_download(sys.argv[2])
        print("download_payload_ok")
    else:
        raise SystemExit(f"unknown command {cmd}")
