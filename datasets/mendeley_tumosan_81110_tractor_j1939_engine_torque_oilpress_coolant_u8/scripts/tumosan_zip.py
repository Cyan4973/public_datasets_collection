"""Reader A: central-directory zip reader (offsets/sizes/CRC from the CD)."""
import struct
import zlib


class ZipError(Exception):
    pass


def read_central_directory(buf):
    """Return (entries, cd_offset, cd_size); entries: name -> dict."""
    eocd = buf.rfind(b"PK\x05\x06", max(0, len(buf) - 65557))
    if eocd < 0:
        raise ZipError("no EOCD record")
    (_sig, disk, cd_disk, n_disk, n_total, cd_size, cd_off, clen) = struct.unpack(
        "<IHHHHIIH", buf[eocd:eocd + 22])
    if disk or cd_disk or n_disk != n_total:
        raise ZipError("multi-disk zip")
    if eocd + 22 + clen != len(buf):
        raise ZipError("trailing bytes after EOCD")
    if cd_off + cd_size != eocd:
        raise ZipError("CD does not end at EOCD")
    entries = {}
    p = cd_off
    for _ in range(n_total):
        if buf[p:p + 4] != b"PK\x01\x02":
            raise ZipError("bad CD signature at %d" % p)
        (_s, _vm, _vn, flags, method, _t, _d, crc, csize, usize, nlen, elen, cmlen,
         _dk, _ia, _ea, off) = struct.unpack("<IHHHHHHIIIHHHHHII", buf[p:p + 46])
        name = buf[p + 46:p + 46 + nlen].decode("utf-8")
        if name in entries:
            raise ZipError("duplicate member " + name)
        entries[name] = dict(flags=flags, method=method, crc=crc, csize=csize,
                             usize=usize, offset=off)
        p += 46 + nlen + elen + cmlen
    if p != eocd:
        raise ZipError("CD size mismatch")
    return entries, cd_off, cd_size


def read_member(buf, entry, name):
    """Inflate one member using CD offset/sizes; check local header and CRC."""
    off = entry["offset"]
    if buf[off:off + 4] != b"PK\x03\x04":
        raise ZipError("bad local header for " + name)
    (_s, _v, _fl, method, _t, _d, _crc, _cs, _us, nlen, elen) = struct.unpack(
        "<IHHHHHIIIHH", buf[off:off + 30])
    lname = buf[off + 30:off + 30 + nlen].decode("utf-8")
    if lname != name:
        raise ZipError("local name mismatch: %r vs %r" % (lname, name))
    if method != 8 or entry["method"] != 8:
        raise ZipError("member not deflated: " + name)
    start = off + 30 + nlen + elen
    comp = buf[start:start + entry["csize"]]
    if len(comp) != entry["csize"]:
        raise ZipError("truncated member " + name)
    d = zlib.decompressobj(-15)
    data = d.decompress(comp) + d.flush()
    if not d.eof or d.unused_data:
        raise ZipError("deflate stream does not end exactly at csize: " + name)
    if len(data) != entry["usize"]:
        raise ZipError("size mismatch for " + name)
    if zlib.crc32(data) & 0xFFFFFFFF != entry["crc"]:
        raise ZipError("CRC mismatch for " + name)
    return data


def check_pins(entries, pins):
    """Every pinned member must be present with the pinned crc/sizes/offset."""
    for name, (crc, cs, us, off) in pins.items():
        e = entries.get(name)
        if e is None:
            raise ZipError("missing member " + name)
        got = (e["crc"], e["csize"], e["usize"], e["offset"])
        if got != (crc, cs, us, off):
            raise ZipError("pin mismatch for %s: %r != %r" % (name, got, (crc, cs, us, off)))
