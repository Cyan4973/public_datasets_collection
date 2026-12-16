#!/usr/bin/env python3
"""Streaming decoder for one range-fetched nested AEMO FPPMW member.

A downloaded ``*.zipentry`` file is the exact byte range of one member of a
weekly ARCHIVE zip: a ZIP local file header followed by the raw deflate stream
of a daily zip. That daily zip in turn holds one deflated CSV as its first
member. ``iter_csv_chunks`` inflates both layers on the fly (never holding
the ~690 MB CSV or the ~88 MB daily zip in memory) and checks both CRC32s and
uncompressed sizes. Pure standard library.
"""
from __future__ import annotations

import struct
import zlib

READ_CHUNK = 1 << 20
LFH_SIG = 0x04034B50


class NestedZipError(Exception):
    pass


def parse_lfh(buf: bytes):
    """Return (name, flag, method, crc, csize, usize, header_len) or None if buf too short."""
    if len(buf) < 30:
        return None
    sig, _ver, flag, method, _t, _d, crc, csize, usize, nl, el = struct.unpack("<IHHHHHIIIHH", buf[:30])
    if sig != LFH_SIG:
        raise NestedZipError("bad local file header signature")
    if len(buf) < 30 + nl + el:
        return None
    name = buf[30:30 + nl].decode("ascii", "replace")
    return name, flag, method, crc, csize, usize, 30 + nl + el


class _InnerZip:
    """Incremental parser of a zip byte stream: local header + deflated first member."""

    def __init__(self):
        self.head = b""
        self.hdr = None
        self.inflater = None
        self.crc = 0
        self.size = 0
        self.tail = b""
        self.done = False

    def feed(self, data: bytes):
        out = []
        if self.done:
            self.tail += data
            return out
        if self.hdr is None:
            self.head += data
            hdr = parse_lfh(self.head)
            if hdr is None:
                return out
            self.hdr = hdr
            name, flag, method, _crc, _cs, _us, hlen = hdr
            if method != 8:
                raise NestedZipError(f"inner member {name} method {method} != 8")
            if not name.upper().endswith(".CSV"):
                raise NestedZipError(f"inner member {name} is not a CSV")
            data = self.head[hlen:]
            self.head = b""
            self.inflater = zlib.decompressobj(-15)
        chunk = self.inflater.decompress(data)
        if chunk:
            self.crc = zlib.crc32(chunk, self.crc)
            self.size += len(chunk)
            out.append(chunk)
        if self.inflater.eof:
            self.done = True
            self.tail = self.inflater.unused_data
        return out

    def finish(self):
        if not self.done:
            raise NestedZipError("inner deflate stream truncated")
        name, flag, _m, crc, _cs, usize, _h = self.hdr
        if flag & 0x0008:
            t = self.tail
            if t[:4] == b"PK\x07\x08":
                t = t[4:]
            if len(t) < 12:
                raise NestedZipError("missing data descriptor")
            crc, _cs, usize = struct.unpack("<III", t[:12])
        if crc != self.crc or usize != (self.size & 0xFFFFFFFF):
            raise NestedZipError(
                f"inner CSV {name}: crc {self.crc:08x}/{crc:08x} size {self.size}/{usize} mismatch")
        return name, self.size, self.crc


def iter_csv_chunks(entry_path: str, expected_member: str, expected_crc: int,
                    expected_inner_size: int, info: dict | None = None):
    """Yield inflated CSV byte chunks of one nested member; raise on any inconsistency."""
    with open(entry_path, "rb") as fh:
        head = fh.read(4096)
        hdr = parse_lfh(head)
        if hdr is None:
            raise NestedZipError("entry too short")
        name, flag, method, _crc, _cs, _us, hlen = hdr
        if name != expected_member:
            raise NestedZipError(f"entry name {name!r} != {expected_member!r}")
        if method != 8 or flag & 0x0008:
            raise NestedZipError(f"outer member method/flag {method}/{flag}")
        outer = zlib.decompressobj(-15)
        inner = _InnerZip()
        ocrc = 0
        osize = 0
        pending = head[hlen:]
        while True:
            if pending:
                data = outer.decompress(pending)
                pending = b""
                if data:
                    ocrc = zlib.crc32(data, ocrc)
                    osize += len(data)
                    for c in inner.feed(data):
                        yield c
                if outer.eof:
                    break
            pending = fh.read(READ_CHUNK)
            if not pending:
                break
        if not outer.eof:
            raise NestedZipError("outer deflate stream truncated")
        rest = outer.unused_data + fh.read()
    if rest:
        raise NestedZipError(f"{len(rest)} trailing bytes after outer deflate stream")
    if ocrc != expected_crc or osize != expected_inner_size:
        raise NestedZipError(
            f"daily zip crc {ocrc:08x}/{expected_crc:08x} size {osize}/{expected_inner_size} mismatch")
    if inner.tail[:4] not in (b"PK\x01\x02", b"PK\x07\x08"):
        raise NestedZipError("daily zip: no central directory after first member")
    csv_name, csv_size, csv_crc = inner.finish()
    if info is not None:
        info.update(csv_member=csv_name, csv_size=csv_size, csv_crc=f"{csv_crc:08x}")


def iter_lines(chunks):
    """Split a stream of byte chunks into lines (bytes, without line terminators)."""
    rem = b""
    for chunk in chunks:
        buf = rem + chunk
        lines = buf.split(b"\n")
        rem = lines.pop()
        for line in lines:
            yield line.rstrip(b"\r")
    if rem:
        yield rem.rstrip(b"\r")
