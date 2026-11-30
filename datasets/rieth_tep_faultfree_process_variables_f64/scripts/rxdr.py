#!/usr/bin/env python3
"""Minimal pure-stdlib reader for R XDR serialization (RData "RDX2"/"RDX3").

Supports exactly the SEXP types needed for a saved data.frame:
NILVALUE (254), SYMSXP (1), LISTSXP (2), CHARSXP (9), LGLSXP (10),
INTSXP (13), REALSXP (14), STRSXP (16), VECSXP (19), REFSXP (255), plus
attribute pairlists and long-vector lengths. Anything else raises.

Numeric vectors are NOT copied: they are returned as `RVector` objects that
record the SEXP type, element count and the byte offset of the big-endian
payload inside the decompressed buffer, so callers can slice large columns
without materialising them.
"""
from __future__ import annotations

import gzip
import struct
from dataclasses import dataclass, field

NILVALUE_SXP = 254
REFSXP = 255
SYMSXP = 1
LISTSXP = 2
CHARSXP = 9
LGLSXP = 10
INTSXP = 13
REALSXP = 14
STRSXP = 16
VECSXP = 19

IS_OBJECT_BIT = 1 << 8
HAS_ATTR_BIT = 1 << 9
HAS_TAG_BIT = 1 << 10

NA_INTEGER = -(2**31)
# R's NA_real_: a NaN whose low 32-bit word is 1954 (0x7A2).
NA_REAL_LOW_WORD = 1954


class RXdrError(ValueError):
    pass


@dataclass
class RSymbol:
    name: str


@dataclass
class RVector:
    sexptype: int
    length: int
    offset: int  # byte offset of first element in the buffer
    attributes: dict = field(default_factory=dict)

    @property
    def element_size(self) -> int:
        return 8 if self.sexptype == REALSXP else 4


@dataclass
class RList:
    sexptype: int  # VECSXP or STRSXP
    items: list
    attributes: dict = field(default_factory=dict)


@dataclass
class RPairList:
    entries: list  # list of (tag_name_or_None, value)
    attributes: dict = field(default_factory=dict)


class Reader:
    def __init__(self, buf: bytes):
        self.buf = buf
        self.mv = memoryview(buf)
        self.pos = 0
        self.refs: list = []

    def _int(self) -> int:
        if self.pos + 4 > len(self.buf):
            raise RXdrError(f"truncated stream at offset {self.pos}")
        (value,) = struct.unpack_from(">i", self.buf, self.pos)
        self.pos += 4
        return value

    def _length(self) -> int:
        n = self._int()
        if n == -1:
            hi = self._int()
            lo = self._int()
            n = (hi << 32) | (lo & 0xFFFFFFFF)
        if n < 0:
            raise RXdrError(f"negative vector length {n} at offset {self.pos}")
        return n

    def header(self) -> None:
        if self.buf[:5] not in (b"RDX2\n", b"RDX3\n"):
            raise RXdrError(f"not an RData XDR stream: {self.buf[:5]!r}")
        if self.buf[5:7] != b"X\n":
            raise RXdrError(f"not XDR format: {self.buf[5:7]!r}")
        self.pos = 7
        version = self._int()
        self._int()  # writer R version
        self._int()  # minimal reader R version
        if version == 3:
            nelen = self._int()
            self.pos += nelen  # native encoding name
        elif version != 2:
            raise RXdrError(f"unsupported serialization version {version}")
        self.version = version

    def _attributes(self, flags: int) -> dict:
        if not flags & HAS_ATTR_BIT:
            return {}
        attr = self.item()
        if not isinstance(attr, RPairList):
            raise RXdrError("attribute block is not a pairlist")
        return {tag: value for tag, value in attr.entries}

    def item(self):
        flags = self._int() & 0xFFFFFFFF
        t = flags & 0xFF
        if t == NILVALUE_SXP:
            return None
        if t == REFSXP:
            idx = flags >> 8
            if idx == 0:
                idx = self._int()
            if not 1 <= idx <= len(self.refs):
                raise RXdrError(f"bad reference index {idx}")
            return self.refs[idx - 1]
        if t == SYMSXP:
            name = self.item()
            if not isinstance(name, str):
                raise RXdrError("symbol name is not a CHARSXP")
            sym = RSymbol(name)
            self.refs.append(sym)
            return sym
        if t == LISTSXP:
            entries = []
            cur_flags = flags
            attrs: dict = {}
            while True:
                if cur_flags & HAS_ATTR_BIT:
                    a = self.item()
                    if entries == [] and isinstance(a, RPairList):
                        attrs = {k: v for k, v in a.entries}
                tag = None
                if cur_flags & HAS_TAG_BIT:
                    sym = self.item()
                    if not isinstance(sym, RSymbol):
                        raise RXdrError("pairlist tag is not a symbol")
                    tag = sym.name
                value = self.item()
                entries.append((tag, value))
                # CDR: either another LISTSXP cell or NILVALUE.
                nxt = self._int() & 0xFFFFFFFF
                nt = nxt & 0xFF
                if nt == NILVALUE_SXP:
                    break
                if nt != LISTSXP:
                    raise RXdrError(f"unexpected pairlist CDR type {nt}")
                cur_flags = nxt
            return RPairList(entries, attrs)
        if t == CHARSXP:
            n = self._int()
            if n == -1:
                return None  # NA_STRING
            if self.pos + n > len(self.buf):
                raise RXdrError("truncated CHARSXP")
            s = bytes(self.buf[self.pos : self.pos + n]).decode("utf-8")
            self.pos += n
            return s
        if t in (LGLSXP, INTSXP, REALSXP):
            n = self._length()
            size = 8 if t == REALSXP else 4
            off = self.pos
            end = off + n * size
            if end > len(self.buf):
                raise RXdrError(f"truncated numeric vector (type {t}, n={n})")
            self.pos = end
            vec = RVector(t, n, off)
            vec.attributes = self._attributes(flags)
            return vec
        if t in (STRSXP, VECSXP):
            n = self._length()
            items = [self.item() for _ in range(n)]
            lst = RList(t, items)
            lst.attributes = self._attributes(flags)
            return lst
        raise RXdrError(f"unsupported SEXP type {t} at offset {self.pos - 4}")

    def int_values(self, vec: RVector) -> tuple:
        if vec.sexptype not in (INTSXP, LGLSXP):
            raise RXdrError("not an integer vector")
        return struct.unpack_from(f">{vec.length}i", self.buf, vec.offset)

    def raw_be(self, vec: RVector, start: int = 0, count: int | None = None) -> memoryview:
        if count is None:
            count = vec.length - start
        if start < 0 or start + count > vec.length:
            raise RXdrError("slice outside vector")
        size = vec.element_size
        a = vec.offset + start * size
        return self.mv[a : a + count * size]


def load_rdata(path: str) -> tuple[Reader, list]:
    """Decompress (gzip) and parse an .RData file; return (reader, entries)."""
    with open(path, "rb") as fh:
        head = fh.read(2)
    if head == b"\x1f\x8b":
        with gzip.open(path, "rb") as fh:
            buf = fh.read()
    else:
        with open(path, "rb") as fh:
            buf = fh.read()
    reader = Reader(buf)
    reader.header()
    top = reader.item()
    if not isinstance(top, RPairList):
        raise RXdrError("top-level object is not a pairlist")
    if reader.pos != len(buf):
        raise RXdrError(f"trailing bytes after top-level pairlist: {len(buf) - reader.pos}")
    return reader, top.entries
