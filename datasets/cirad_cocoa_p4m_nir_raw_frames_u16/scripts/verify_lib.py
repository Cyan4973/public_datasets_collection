"""Independent re-derivation path for verify.sh.

Deliberately does not use tarfile or p4m_lib's TIFF parser: it walks the
gzip stream with zlib and parses ustar/GNU/pax headers by hand, and reads
the TIFF IFD with its own minimal reader. Pure standard library.
"""
from __future__ import annotations

import re
import struct
import zlib

CHUNK = 1 << 20


def _octal(field: bytes) -> int:
    s = field.split(b"\0", 1)[0].strip()
    if not s:
        return 0
    if field[0] & 0x80:  # GNU base-256
        v = int.from_bytes(field, "big") & ~(0x80 << (8 * (len(field) - 1)))
        return v
    return int(s, 8)


class _GzStream:
    def __init__(self, path):
        self.fh = open(path, "rb")
        self.d = zlib.decompressobj(16 + zlib.MAX_WBITS)
        self.buf = bytearray()
        self.eof = False

    def _fill(self, n):
        while len(self.buf) < n and not self.eof:
            raw = self.fh.read(CHUNK)
            if not raw:
                self.buf += self.d.flush()
                self.eof = True
                break
            out = self.d.decompress(raw)
            self.buf += out
            while self.d.eof and self.d.unused_data:
                rest = self.d.unused_data
                self.d = zlib.decompressobj(16 + zlib.MAX_WBITS)
                self.buf += self.d.decompress(rest)

    def read(self, n) -> bytes:
        self._fill(n)
        out = bytes(self.buf[:n])
        del self.buf[:n]
        return out

    def skip(self, n):
        while n > 0:
            take = min(n, CHUNK)
            got = self.read(take)
            if not got:
                raise ValueError("unexpected end of gzip stream while skipping")
            n -= len(got)

    def close(self):
        self.fh.close()


def walk_tar_gz(path, want):
    """Yield (name, typeflag, size, data_or_None); data is read only when want(name) is true."""
    s = _GzStream(path)
    long_name = None
    pax_path = None
    try:
        while True:
            h = s.read(512)
            if len(h) < 512:
                raise ValueError("truncated tar header")
            if h == b"\0" * 512:
                return
            chk = _octal(h[148:156])
            if chk != sum(h[:148]) + 32 * 8 + sum(h[156:]):
                raise ValueError("tar header checksum mismatch")
            typ = h[156:157]
            size = _octal(h[124:136])
            padded = (size + 511) // 512 * 512
            if typ == b"L":
                long_name = s.read(padded)[:size].split(b"\0", 1)[0].decode("utf-8")
                continue
            if typ == b"x":
                rec = s.read(padded)[:size].decode("utf-8")
                for line in rec.splitlines():
                    m = re.match(r"^\d+ path=(.*)$", line)
                    if m:
                        pax_path = m.group(1)
                continue
            if typ == b"g":
                s.skip(padded)
                continue
            name = h[0:100].split(b"\0", 1)[0].decode("utf-8")
            if h[257:262] == b"ustar":
                prefix = h[345:500].split(b"\0", 1)[0].decode("utf-8")
                if prefix:
                    name = prefix + "/" + name
            if long_name is not None:
                name = long_name
            if pax_path is not None:
                name = pax_path
            long_name = pax_path = None
            if typ in (b"0", b"\0") and want(name):
                data = s.read(padded)[:size]
                if len(data) != size:
                    raise ValueError(f"truncated member {name}")
                yield name, typ, size, data
            else:
                s.skip(padded)
                yield name, typ, size, None
    finally:
        s.close()


def read_ifd(data: bytes) -> dict[int, tuple[int, int, int]]:
    """{tag: (type, count, value_or_offset)} with SHORT/LONG singletons resolved."""
    assert data[:4] == b"II*\x00", "not little-endian TIFF"
    (ifd,) = struct.unpack_from("<I", data, 4)
    (n,) = struct.unpack_from("<H", data, ifd)
    out = {}
    for i in range(n):
        tag, typ, count, val = struct.unpack_from("<HHII", data, ifd + 2 + 12 * i)
        if typ == 3 and count == 1:
            val &= 0xFFFF
        out[tag] = (typ, count, val)
    return out


def band_from_xmp(data: bytes, ifd) -> tuple[str, str]:
    typ, count, off = ifd[700]
    x = data[off:off + count]
    a = re.search(rb'drone-dji:BandName="([^"]*)"', x)
    b = re.search(rb"<Camera:BandName>([^<]*)<", x)
    return (a.group(1).decode() if a else "", b.group(1).decode() if b else "")
