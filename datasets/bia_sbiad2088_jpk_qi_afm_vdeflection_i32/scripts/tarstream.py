#!/usr/bin/env python3
"""Stream a (possibly truncated) .tar.gz prefix member by member.

Used by download.sh (member listing / payload validation) and build.sh.
verify.sh deliberately uses its own independent gzip/tar/ZIP code path.

The reader never materialises the whole tar: members are skipped or copied
in bounded pieces. A truncated final member is reported with
``member.truncated = True`` and iteration stops.
"""
from __future__ import annotations

import zlib
from typing import BinaryIO, Iterator

PIECE = 8 << 20


class GzipPrefixReader:
    """Sequential reader over the decompressed bytes of a gzip prefix."""

    def __init__(self, handle: BinaryIO, chunk: int = PIECE) -> None:
        self.handle = handle
        self.chunk = chunk
        self.decomp = zlib.decompressobj(16 + zlib.MAX_WBITS)
        self.buf = bytearray()
        self.input_exhausted = False
        self.stream_complete = False
        self.offset = 0  # decompressed bytes handed out so far

    def _fill(self, need: int) -> None:
        while len(self.buf) < need and not self.input_exhausted:
            data = self.handle.read(self.chunk)
            if not data:
                self.input_exhausted = True
                break
            while data:
                self.buf += self.decomp.decompress(data)
                if self.decomp.eof:
                    data = self.decomp.unused_data
                    if data:  # concatenated gzip member
                        self.decomp = zlib.decompressobj(16 + zlib.MAX_WBITS)
                    else:
                        self.stream_complete = True
                else:
                    data = b""

    def read(self, n: int) -> bytes:
        self._fill(n)
        take = min(n, len(self.buf))
        out = bytes(self.buf[:take])
        del self.buf[:take]
        self.offset += take
        return out

    def skip(self, n: int) -> int:
        done = 0
        while done < n:
            piece = self.read(min(PIECE, n - done))
            if not piece:
                break
            done += len(piece)
        return done


class Member:
    def __init__(self, reader: GzipPrefixReader, name: str, raw_name: str, typeflag: str, size: int, header_offset: int) -> None:
        self.reader = reader
        self.name = name
        self.raw_name = raw_name
        self.typeflag = typeflag
        self.size = size
        self.header_offset = header_offset
        self.data_offset = header_offset + 512
        self.consumed = 0
        self.truncated = False

    def read_all(self) -> bytes:
        data = self.reader.read(self.size - self.consumed)
        self.consumed += len(data)
        return data

    def copy_to(self, out: BinaryIO) -> int:
        while self.consumed < self.size:
            piece = self.reader.read(min(PIECE, self.size - self.consumed))
            if not piece:
                break
            out.write(piece)
            self.consumed += len(piece)
        return self.consumed


def normalize_name(raw: str) -> str:
    """'.\\AFM/cell_height/x' -> 'AFM/cell_height/x' (archive written on Windows)."""
    name = raw.replace("\\", "/")
    while name.startswith("./"):
        name = name[2:]
    return name


def _octal(field: bytes) -> int:
    if field and field[0] & 0x80:  # GNU base-256
        value = int.from_bytes(field, "big")
        return value & ~(0x80 << (8 * (len(field) - 1)))
    text = field.split(b"\0", 1)[0].strip()
    return int(text, 8) if text else 0


def iter_members(reader: GzipPrefixReader) -> Iterator[Member]:
    long_name: str | None = None
    while True:
        header_offset = reader.offset
        header = reader.read(512)
        if len(header) < 512:
            return
        if header == b"\0" * 512:
            return
        stored = _octal(header[148:156])
        calc = sum(header[:148]) + 8 * 32 + sum(header[156:])
        if stored != calc:
            raise ValueError(f"tar header checksum mismatch at offset {header_offset}")
        raw_name = header[0:100].split(b"\0", 1)[0].decode("utf-8", "replace")
        if header[257:263] == b"ustar\0":  # POSIX prefix field
            prefix = header[345:500].split(b"\0", 1)[0].decode("utf-8", "replace")
            if prefix:
                raw_name = prefix + "/" + raw_name
        size = _octal(header[124:136])
        typeflag = chr(header[156]) if header[156] else "0"
        if typeflag in ("L", "x", "g"):
            payload = reader.read(size)
            pad = (-size) % 512
            if len(payload) < size or reader.skip(pad) < pad:
                return
            if typeflag == "L":
                long_name = payload.split(b"\0", 1)[0].decode("utf-8", "replace")
            elif typeflag == "x":
                for record in payload.decode("utf-8", "replace").split("\n"):
                    if " path=" in record:
                        long_name = record.split(" path=", 1)[1]
            continue
        if long_name is not None:
            raw_name, long_name = long_name, None
        member = Member(reader, normalize_name(raw_name), raw_name, typeflag, size, header_offset)
        yield member
        if member.consumed < member.size:
            member.consumed += reader.skip(member.size - member.consumed)
        if member.consumed < member.size:
            member.truncated = True
            return
        pad = (-size) % 512
        if reader.skip(pad) < pad:
            return
