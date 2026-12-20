"""Minimal pure-stdlib MAT v5 (little-endian, uncompressed) element walker.

Works on any object exposing ``read(offset, length) -> bytes`` so the same code
walks a full local file, a sparse set of fetched byte ranges, or remote ranges
(discovery). Only the structural tags are read; bulk data is never touched
unless asked for explicitly.
"""
import struct

MI = {1: "miINT8", 2: "miUINT8", 3: "miINT16", 4: "miUINT16", 5: "miINT32",
      6: "miUINT32", 7: "miSINGLE", 9: "miDOUBLE", 12: "miINT64", 13: "miUINT64",
      14: "miMATRIX", 15: "miCOMPRESSED", 16: "miUTF8", 17: "miUTF16", 18: "miUTF32"}
MX = {1: "cell", 2: "struct", 3: "object", 4: "char", 5: "sparse", 6: "double",
      7: "single", 8: "int8", 9: "uint8", 10: "int16", 11: "uint16", 12: "int32",
      13: "uint32", 14: "int64", 15: "uint64"}
MI_SIZE = {1: 1, 2: 1, 3: 2, 4: 2, 5: 4, 6: 4, 7: 4, 9: 8, 12: 8, 13: 8}
# class -> the only data type accepted for its real part (no MATLAB type demotion)
NATIVE_MI = {"double": 9, "single": 7, "int8": 1, "uint8": 2, "int16": 3, "uint16": 4,
             "int32": 5, "uint32": 6, "int64": 12, "uint64": 13}


class MatError(ValueError):
    pass


class FileReader:
    def __init__(self, path):
        self.f = open(path, "rb")
        self.f.seek(0, 2)
        self.size = self.f.tell()

    def read(self, off, n):
        if off < 0 or off + n > self.size:
            raise MatError(f"read past end: {off}+{n} > {self.size}")
        self.f.seek(off)
        b = self.f.read(n)
        if len(b) != n:
            raise MatError("short read")
        return b


class SparseReader:
    """Serves reads from a dict {offset: bytes} of fetched ranges."""

    def __init__(self, fragments, size):
        self.frags = sorted(fragments.items())
        self.size = size

    def read(self, off, n):
        for start, data in self.frags:
            if start <= off and off + n <= start + len(data):
                return data[off - start: off - start + n]
        raise MatError(f"byte range {off}+{n} not covered by fetched fragments")


def pad8(n):
    return (n + 7) & ~7


def read_tag(r, off):
    """Return (type, nbytes, data_offset, next_offset) for the element at off."""
    t, n = struct.unpack("<II", r.read(off, 8))
    if t >> 16:  # small data element format
        nb = t >> 16
        t &= 0xFFFF
        if nb > 4:
            raise MatError(f"bad small element at {off}")
        return t, nb, off + 4, off + 8
    return t, n, off + 8, off + 8 + pad8(n)


def read_header(r):
    h = r.read(0, 128)
    if not h.startswith(b"MATLAB 5.0 MAT-file"):
        raise MatError("not a MAT v5 file")
    ver, endian = struct.unpack("<H2s", h[124:128])
    if endian != b"IM" or ver != 0x0100:
        raise MatError(f"unsupported MAT header version={ver:#x} endian={endian!r}")
    return h[:116].rstrip(b" \x00").decode("latin-1")


def parse_matrix(r, off):
    """Parse an miMATRIX element header at off (tag included).

    Returns a dict with class, dims, name, end offset, and either struct field
    names + field offsets or the real-part data tag (type/nbytes/offset).
    """
    t, n, doff, end = read_tag(r, off)
    if t == 15:
        raise MatError(f"miCOMPRESSED element at {off} (refused)")
    if t != 14:
        raise MatError(f"expected miMATRIX at {off}, got type {t}")
    info = {"offset": off, "nbytes": n, "end": end}
    if n == 0:
        info.update(cls="empty", dims=[], name="")
        return info
    # array flags
    ft, fn, fdo, p = read_tag(r, doff)
    if ft != 6 or fn != 8:
        raise MatError(f"bad array flags at {doff}")
    flags, _nzmax = struct.unpack("<II", r.read(fdo, 8))
    cls = MX.get(flags & 0xFF, f"class{flags & 0xFF}")
    info["cls"] = cls
    info["complex"] = bool(flags & 0x800)
    info["logical"] = bool(flags & 0x200)
    # dims
    dt, dn, ddo, p = read_tag(r, p)
    if dt != 5 or dn % 4:
        raise MatError(f"bad dims at {p}")
    info["dims"] = list(struct.unpack(f"<{dn // 4}i", r.read(ddo, dn)))
    # name
    nt, nn, ndo, p = read_tag(r, p)
    if nt not in (1, 2, 16):
        raise MatError(f"bad array name tag at {ndo}")
    info["name"] = r.read(ndo, nn).decode("latin-1") if nn else ""
    if cls == "struct":
        lt, ln, ldo, p = read_tag(r, p)
        if lt != 5 or ln != 4:
            raise MatError("bad field-name length element")
        flen = struct.unpack("<i", r.read(ldo, 4))[0]
        fnt, fnn, fndo, p = read_tag(r, p)
        if fnt != 1 or flen <= 0 or fnn % flen:
            raise MatError("bad field-name element")
        raw = r.read(fndo, fnn)
        names = [raw[i:i + flen].split(b"\x00")[0].decode("latin-1") for i in range(0, fnn, flen)]
        info["fields"] = names
        count = 1
        for d in info["dims"]:
            count *= d
        offs = []
        q = p
        for _ in range(count * len(names)):
            offs.append(q)
            _t, _n, _d, q = read_tag(r, q)
        if q != end:
            raise MatError(f"struct fields end at {q}, element ends at {end}")
        info["field_offsets"] = offs
    elif cls in NATIVE_MI:
        rt, rn, rdo, p = read_tag(r, p)
        info["data_type"] = rt
        info["data_nbytes"] = rn
        info["data_offset"] = rdo
        if info["complex"]:
            raise MatError("complex arrays not supported")
    return info


def top_level(r, size):
    """Yield parse_matrix() dicts for every top-level element."""
    off = 128
    while off < size:
        info = parse_matrix(r, off)
        yield info
        off = info["end"]
    if off != size:
        raise MatError(f"top-level chain ends at {off}, file size {size}")
