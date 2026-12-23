"""Pure-stdlib MAT v5 (Level 5) reader for little-endian files whose top-level
variables are miCOMPRESSED (type 15) elements wrapping one miMATRIX (type 14)
each, as written by MATLAB ``save`` (-v7). Uncompressed top-level miMATRIX
elements are accepted too.

Only numeric (non-complex, non-sparse) arrays are decoded. Variables are
returned by name, never by position. The real part is returned as raw
little-endian bytes of its *stored* MAT data type together with that type, so
callers can refuse demoted storage (e.g. a double array saved as miINT32).
"""
import struct
import zlib

MI_SIZE = {1: 1, 2: 1, 3: 2, 4: 2, 5: 4, 6: 4, 7: 4, 9: 8, 12: 8, 13: 8}
MX_NUMERIC = {6: "double", 7: "single", 8: "int8", 9: "uint8", 10: "int16",
              11: "uint16", 12: "int32", 13: "uint32", 14: "int64", 15: "uint64"}


class MatError(ValueError):
    pass


def _pad8(n):
    return (n + 7) & ~7


def _tag(buf, off):
    """Return (type, nbytes, data_off, next_off) of the data element at off."""
    if off + 8 > len(buf):
        raise MatError(f"tag at {off} runs past end ({len(buf)})")
    t, n = struct.unpack_from("<II", buf, off)
    if t >> 16:  # small data element: 2-byte nbytes, 2-byte type, 4 data bytes
        nb, t = t >> 16, t & 0xFFFF
        if nb > 4:
            raise MatError(f"bad small element at {off}")
        return t, nb, off + 4, off + 8
    end = off + 8 + n
    if end > len(buf):
        raise MatError(f"element at {off} (type {t}, {n} bytes) runs past end")
    return t, n, off + 8, off + 8 + _pad8(n)


def parse_header(buf):
    if len(buf) < 128 or not buf.startswith(b"MATLAB 5.0 MAT-file"):
        raise MatError("not a MAT v5 file")
    ver, endian = struct.unpack_from("<H2s", buf, 124)
    if endian != b"IM" or ver != 0x0100:
        raise MatError(f"unsupported MAT header version={ver:#x} endian={endian!r}")
    return buf[:116].rstrip(b" \x00").decode("latin-1")


def parse_matrix(m):
    """Parse a standalone miMATRIX element (tag included) held in bytes m."""
    t, n, doff, end = _tag(m, 0)
    if t != 14:
        raise MatError(f"expected miMATRIX, got type {t}")
    ft, fn, fdo, p = _tag(m, doff)
    if ft != 6 or fn != 8:
        raise MatError("bad array-flags subelement")
    flags = struct.unpack_from("<I", m, fdo)[0]
    cls = flags & 0xFF
    info = {"class_code": cls, "complex": bool(flags & 0x800),
            "logical": bool(flags & 0x200)}
    dt, dn, ddo, p = _tag(m, p)
    if dt != 5 or dn % 4 or dn < 8:
        raise MatError("bad dimensions subelement")
    info["dims"] = list(struct.unpack_from(f"<{dn // 4}i", m, ddo))
    nt, nn, ndo, p = _tag(m, p)
    if nt not in (1, 2, 16):
        raise MatError("bad array-name subelement")
    info["name"] = bytes(m[ndo:ndo + nn]).decode("latin-1")
    info["class"] = MX_NUMERIC.get(cls, f"class{cls}")
    if cls in MX_NUMERIC:
        if info["complex"]:
            raise MatError(f"complex array {info['name']!r} not supported")
        rt, rn, rdo, p = _tag(m, p)
        if rt not in MI_SIZE or rn % MI_SIZE[rt]:
            raise MatError(f"bad real-part subelement of {info['name']!r}")
        count = 1
        for d in info["dims"]:
            count *= d
        if rn // MI_SIZE[rt] != count:
            raise MatError(f"{info['name']!r}: {rn // MI_SIZE[rt]} values, dims imply {count}")
        info["data_type"] = rt
        info["data"] = bytes(m[rdo:rdo + rn])
        if p != end and _pad8(p) != _pad8(end):
            raise MatError(f"{info['name']!r}: trailing subelements (imaginary part?)")
    return info


def read_variables(buf):
    """Return (header_text, [info, ...]) for every top-level variable."""
    text = parse_header(buf)
    out = []
    off = 128
    while off < len(buf):
        t, n, doff, nxt = _tag(buf, off)
        if t == 15:
            d = zlib.decompressobj()
            m = d.decompress(buf[doff:doff + n])
            if not d.eof:
                raise MatError(f"truncated miCOMPRESSED stream at {off}")
            out.append(parse_matrix(m))
            off = doff + n  # compressed elements are not padded
        elif t == 14:
            out.append(parse_matrix(buf[off:nxt]))
            off = nxt
        else:
            raise MatError(f"unexpected top-level element type {t} at {off}")
    if off != len(buf):
        raise MatError(f"top-level chain ends at {off}, file size {len(buf)}")
    return text, out


def get_variable(buf, name):
    text, vs = read_variables(buf)
    hits = [v for v in vs if v["name"] == name]
    if len(hits) != 1:
        raise MatError(f"variable {name!r} found {len(hits)} times (have {[v['name'] for v in vs]})")
    return text, hits[0], vs
