"""Minimal streaming MATLAB Level-5 MAT-file reader (pure standard library).

Only what the NASA PCoE IGBT aging files need: the 128-byte header, top-level
miCOMPRESSED / miMATRIX elements, and miMATRIX sub-elements of class struct,
char and numeric (double and friends). Data are read sequentially from any
file-like object with ``read(n)``; miCOMPRESSED payloads are inflated
incrementally with ``zlib.decompressobj`` so a ~350 MB variable never sits in
memory. Callers choose per path whether a numeric array is materialized or
skipped.
"""

from __future__ import annotations

import struct
import zlib

MI_INT8 = 1
MI_UINT8 = 2
MI_INT16 = 3
MI_UINT16 = 4
MI_INT32 = 5
MI_UINT32 = 6
MI_SINGLE = 7
MI_DOUBLE = 9
MI_INT64 = 12
MI_UINT64 = 13
MI_MATRIX = 14
MI_COMPRESSED = 15
MI_UTF8 = 16
MI_UTF16 = 17
MI_UTF32 = 18

MX_CELL = 1
MX_STRUCT = 2
MX_OBJECT = 3
MX_CHAR = 4
MX_SPARSE = 5
MX_DOUBLE = 6

MI_FORMATS = {
    MI_INT8: "b", MI_UINT8: "B", MI_INT16: "h", MI_UINT16: "H",
    MI_INT32: "i", MI_UINT32: "I", MI_SINGLE: "f", MI_DOUBLE: "d",
    MI_INT64: "q", MI_UINT64: "Q", MI_UTF8: "B", MI_UTF16: "H", MI_UTF32: "I",
}
MI_SIZES = {k: struct.calcsize("<" + v) for k, v in MI_FORMATS.items()}


TRACE = None  # optional callable(path, cls, dims) invoked at every array start


class MatError(ValueError):
    pass


class Reader:
    """Exact-length sequential reads with an offset counter."""

    def __init__(self, raw):
        self.raw = raw
        self.offset = 0

    def read(self, n: int) -> bytes:
        parts = []
        left = n
        while left > 0:
            chunk = self.raw.read(left)
            if not chunk:
                raise MatError(f"unexpected EOF: wanted {n} bytes at offset {self.offset}")
            parts.append(chunk)
            left -= len(chunk)
        data = parts[0] if len(parts) == 1 else b"".join(parts)
        self.offset += n
        return data

    def skip(self, n: int) -> None:
        while n > 0:
            step = min(n, 1 << 22)
            self.read(step)
            n -= step


class InflateStream:
    """File-like view of the inflated bytes of one miCOMPRESSED element."""

    def __init__(self, parent: Reader, compressed_bytes: int):
        self.parent = parent
        self.remaining = compressed_bytes
        self.dec = zlib.decompressobj()
        self.buf = b""
        self.pos = 0
        self.total_out = 0

    def read(self, n: int) -> bytes:
        while len(self.buf) - self.pos < n and not self._exhausted():
            self._pump()
        out = self.buf[self.pos:self.pos + n]
        self.pos += len(out)
        if self.pos > (1 << 22):
            self.buf = self.buf[self.pos:]
            self.pos = 0
        self.total_out += len(out)
        return out

    def _exhausted(self) -> bool:
        return self.dec.eof

    def _pump(self) -> None:
        if self.dec.unconsumed_tail:
            produced = self.dec.decompress(self.dec.unconsumed_tail, 1 << 22)
        elif self.remaining > 0:
            raw = self.parent.read(min(self.remaining, 1 << 20))
            self.remaining -= len(raw)
            produced = self.dec.decompress(raw, 1 << 22)
        else:
            produced = self.dec.flush()
            if not self.dec.eof:
                raise MatError("truncated zlib stream in miCOMPRESSED element")
        if produced:
            self.buf = self.buf[self.pos:] + produced
            self.pos = 0

    def finish(self) -> None:
        """The compressed element must hold exactly one zlib stream and nothing else."""
        if len(self.buf) - self.pos:
            raise MatError("trailing inflated bytes after miMATRIX in miCOMPRESSED element")
        while not self.dec.eof:
            self._pump()
            if len(self.buf) - self.pos:
                raise MatError("trailing inflated bytes after miMATRIX in miCOMPRESSED element")
        if self.remaining or self.dec.unused_data:
            raise MatError("trailing compressed bytes in miCOMPRESSED element")


def read_tag(r: Reader) -> tuple[int, int, bytes | None]:
    """Return (type, nbytes, small_data_or_None). Small elements consume 8 bytes."""
    head = r.read(8)
    word, n = struct.unpack("<II", head)
    if word >> 16:
        mtype = word & 0xFFFF
        nbytes = word >> 16
        if nbytes > 4:
            raise MatError(f"small data element longer than 4 bytes: {nbytes}")
        return mtype, nbytes, head[4:4 + nbytes]
    return word, n, None


def pad8(n: int) -> int:
    return (8 - n % 8) % 8


def read_element(r: Reader) -> tuple[int, bytes]:
    """Read one complete non-matrix sub-element (with padding)."""
    mtype, nbytes, small = read_tag(r)
    if small is not None:
        return mtype, small
    data = r.read(nbytes)
    r.skip(pad8(nbytes))
    return mtype, data


def decode_values(mtype: int, data: bytes) -> tuple:
    fmt = MI_FORMATS.get(mtype)
    if fmt is None:
        raise MatError(f"unsupported numeric data type {mtype}")
    size = MI_SIZES[mtype]
    if len(data) % size:
        raise MatError("numeric payload length not a multiple of element size")
    return struct.unpack(f"<{len(data) // size}{fmt}", data)


def read_header(r: Reader) -> str:
    head = r.read(128)
    text = head[:116].decode("latin-1", "replace").rstrip()
    version, endian = struct.unpack_from("<H2s", head, 124)
    if endian != b"IM" or version != 0x0100:
        raise MatError(f"not a little-endian Level-5 MAT file (version={version:#x} endian={endian!r})")
    if not text.startswith("MATLAB 5.0 MAT-file"):
        raise MatError(f"unexpected MAT header text: {text[:60]!r}")
    return text


def parse_matrix_body(r: Reader, nbytes: int, path: tuple, visit, want_numeric) -> object:
    """Parse the body of an miMATRIX element of known size; return a small value.

    Returns: dict for struct (field -> value or list of dicts), str for char,
    bytes payload / tuple for wanted numerics, None for skipped arrays.
    ``want_numeric(path, cls, dims)`` returns True when the real-part raw bytes
    of a numeric array should be kept (returned as (mtype, bytes)).
    """
    start = r.offset
    if nbytes == 0:
        return None
    mtype, flags = read_element(r)
    if mtype != MI_UINT32 or len(flags) != 8:
        raise MatError(f"bad array flags at {path}")
    flag_word = struct.unpack_from("<I", flags, 0)[0]
    cls = flag_word & 0xFF
    complex_ = bool(flag_word & 0x0800)
    mtype, dims_raw = read_element(r)
    if mtype != MI_INT32:
        raise MatError(f"bad dimensions element at {path}")
    dims = decode_values(MI_INT32, dims_raw)
    mtype, name_raw = read_element(r)
    if mtype not in (MI_INT8, MI_UINT8) and name_raw:
        raise MatError(f"bad array name element at {path}")
    array_name = name_raw.split(b"\0", 1)[0].decode("latin-1")
    count = 1
    for d in dims:
        count *= d
    if TRACE is not None:
        TRACE(path, cls, dims)
    result: object = None
    if cls == MX_STRUCT:
        mtype, flen_raw = read_element(r)
        if mtype != MI_INT32 or len(flen_raw) != 4:
            raise MatError(f"bad field-name length at {path}")
        flen = struct.unpack("<i", flen_raw)[0]
        mtype, names_raw = read_element(r)
        if flen <= 0 or len(names_raw) % flen:
            raise MatError(f"bad field-name table at {path}")
        names = [
            names_raw[i:i + flen].split(b"\0", 1)[0].decode("ascii")
            for i in range(0, len(names_raw), flen)
        ]
        elems = []
        for e in range(count):
            fields: dict = {"__fields__": names}
            for name in names:
                sub_type, sub_bytes, small = read_tag(r)
                if sub_type != MI_MATRIX or small is not None:
                    raise MatError(f"struct field {name} at {path} is not miMATRIX")
                sub_start = r.offset
                fields[name] = parse_matrix_body(r, sub_bytes, path + ((e, name),), visit, want_numeric)
                used = r.offset - sub_start
                if used > sub_bytes:
                    raise MatError(f"field {name} at {path} overran its element")
                r.skip(sub_bytes - used)
            elems.append(fields)
            if visit is not None:
                visit(path, e, count, fields)
        result = {"__struct__": True, "name": array_name, "dims": dims, "elems": elems}
    elif cls == MX_CHAR:
        mtype, data = read_element(r)
        if mtype in (MI_UINT16, MI_UTF16):
            result = "".join(chr(c) for c in decode_values(MI_UINT16, data))
        elif mtype in (MI_UINT8, MI_INT8, MI_UTF8):
            result = data.decode("utf-8", "replace")
        else:
            result = f"<char type {mtype}>"
    elif cls in (MX_CELL, MX_OBJECT, MX_SPARSE):
        r.skip(nbytes - (r.offset - start))
        result = ("<skipped class>", cls, dims)
    elif 6 <= cls <= 15:
        mtype, n_real, small = read_tag(r)
        if small is not None:
            real = small
            keep = True
        else:
            keep = want_numeric(path, cls, dims) or n_real <= 64
            if keep:
                real = r.read(n_real)
                r.skip(pad8(n_real))
            else:
                r.skip(n_real + pad8(n_real))
                real = None
        result = {"__numeric__": True, "name": array_name, "cls": cls, "dims": dims, "mtype": mtype,
                  "nbytes": n_real, "complex": complex_, "real": real}
        # Imaginary part (if any) and anything else is skipped by the caller.
    else:
        raise MatError(f"unsupported array class {cls} at {path}")
    used = r.offset - start
    if used > nbytes:
        raise MatError(f"array at {path} overran its element ({used} > {nbytes})")
    r.skip(nbytes - used)
    return result


def iter_variables(raw, visit=None, want_numeric=lambda p, c, d: False):
    """visit(path, elem_index, elem_count, fields) fires after each struct element."""
    """Yield (name, value) for each top-level variable of a MAT file stream."""
    r = Reader(raw)
    read_header(r)
    while True:
        head = r.raw.read(8)
        if not head:
            return
        if len(head) < 8:
            head += r.read(8 - len(head))
        r.offset += 8
        mtype, nbytes = struct.unpack("<II", head)
        if mtype == MI_COMPRESSED:
            inner = InflateStream(r, nbytes)
            ir = Reader(inner)
            sub_type, sub_bytes = struct.unpack("<II", ir.read(8))
            if sub_type != MI_MATRIX:
                raise MatError(f"compressed element holds type {sub_type}, not miMATRIX")
            value = parse_matrix_body(ir, sub_bytes, (), visit, want_numeric)
            inner.finish()
            yield value
        elif mtype == MI_MATRIX:
            yield parse_matrix_body(r, nbytes, (), visit, want_numeric)
            r.skip(pad8(nbytes))
        else:
            raise MatError(f"unexpected top-level element type {mtype}")
