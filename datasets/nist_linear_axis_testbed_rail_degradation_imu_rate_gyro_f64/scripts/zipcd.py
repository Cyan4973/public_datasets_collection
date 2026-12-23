"""Minimal, strict ZIP central-directory / local-header parser (pure stdlib).

Used to range-fetch individual members of large remote ZIP archives:
  * parse_tail(tail_bytes, file_size) -> list of central-directory entries,
    given the last N bytes of the archive (must contain EOCD, the optional
    zip64 locator/record, and the whole central directory).
  * local_data_offset(local_header_bytes, entry) -> offset of the member's
    compressed data relative to the local header start, after checking the
    local header signature, name and method against the central entry.
  * inflate_member(raw, entry) -> decompressed bytes, CRC32 and size checked.
"""
import struct
import zlib

EOCD_SIG = 0x06054B50
Z64_LOC_SIG = 0x07064B50
Z64_EOCD_SIG = 0x06064B50
CD_SIG = 0x02014B50
LH_SIG = 0x04034B50
LOCAL_HEADER_FIXED = 30


class ZipError(ValueError):
    pass


def _find_eocd(tail):
    # EOCD is 22 bytes + comment (<= 65535); search backwards.
    lo = max(0, len(tail) - 22 - 65535)
    i = len(tail) - 22
    while i >= lo:
        if struct.unpack_from("<I", tail, i)[0] == EOCD_SIG:
            comment_len = struct.unpack_from("<H", tail, i + 20)[0]
            if i + 22 + comment_len == len(tail):
                return i
        i -= 1
    raise ZipError("end-of-central-directory record not found in tail")


def parse_tail(tail, file_size):
    """Return (entries, info) for an archive of total size file_size whose last
    len(tail) bytes are given."""
    base = file_size - len(tail)  # absolute offset of tail[0]
    if base < 0:
        raise ZipError("tail longer than file")
    e = _find_eocd(tail)
    (_sig, disk_no, cd_disk, n_disk, n_total, cd_size, cd_off, _clen) = struct.unpack_from(
        "<IHHHHIIH", tail, e)
    zip64 = False
    if e >= 20 and struct.unpack_from("<I", tail, e - 20)[0] == Z64_LOC_SIG:
        _s, z64_disk, z64_off, z64_ndisks = struct.unpack_from("<IIQI", tail, e - 20)
        rel = z64_off - base
        if rel < 0 or rel + 56 > len(tail):
            raise ZipError("zip64 EOCD record outside fetched tail")
        (sig, _rsz, _vm, _vn, disk_no, cd_disk, n_disk, n_total, cd_size, cd_off) = struct.unpack_from(
            "<IQHHIIQQQQ", tail, rel)
        if sig != Z64_EOCD_SIG:
            raise ZipError("bad zip64 EOCD signature")
        zip64 = True
    elif 0xFFFF in (n_disk, n_total) or 0xFFFFFFFF in (cd_size, cd_off):
        raise ZipError("EOCD has zip64 sentinels but no zip64 locator")
    if disk_no != 0 or cd_disk != 0 or n_disk != n_total:
        raise ZipError("multi-disk archives are not supported")
    # The central directory ends where the zip64 EOCD record (or the EOCD) starts.
    cd_end = z64_off if zip64 else base + e
    if cd_off + cd_size != cd_end:
        raise ZipError("central directory offset+size %d+%d != %d" % (cd_off, cd_size, cd_end))
    rel = cd_off - base
    if rel < 0:
        raise ZipError("central directory starts before fetched tail (need %d more bytes)" % (-rel))
    entries = []
    p = rel
    stop = rel + cd_size
    while p < stop:
        if struct.unpack_from("<I", tail, p)[0] != CD_SIG:
            raise ZipError("bad central-directory entry signature at %d" % (p + base))
        (_s, _vm, _vn, flags, method, _mt, _md, crc, csize, usize, nlen, xlen, clen,
         disk_start, _ia, _ea, lh_off) = struct.unpack_from("<IHHHHHHIIIHHHHHII", tail, p)
        name_b = bytes(tail[p + 46:p + 46 + nlen])
        extra = bytes(tail[p + 46 + nlen:p + 46 + nlen + xlen])
        # zip64 extended information extra field
        need = [usize == 0xFFFFFFFF, csize == 0xFFFFFFFF, lh_off == 0xFFFFFFFF]
        if any(need):
            q = 0
            found = False
            while q + 4 <= len(extra):
                hid, hlen = struct.unpack_from("<HH", extra, q)
                if hid == 0x0001:
                    found = True
                    r = q + 4
                    if need[0]:
                        usize = struct.unpack_from("<Q", extra, r)[0]; r += 8
                    if need[1]:
                        csize = struct.unpack_from("<Q", extra, r)[0]; r += 8
                    if need[2]:
                        lh_off = struct.unpack_from("<Q", extra, r)[0]; r += 8
                    break
                q += 4 + hlen
            if not found:
                raise ZipError("zip64 sentinel without zip64 extra field")
        name = name_b.decode("utf-8" if flags & 0x800 else "cp437")
        entries.append({
            "name": name, "flags": flags, "method": method, "crc32": crc,
            "csize": csize, "usize": usize, "lh_off": lh_off, "name_bytes": name_b,
        })
        p += 46 + nlen + xlen + clen
    if p != stop:
        raise ZipError("central directory overran its declared size")
    if len(entries) != n_total:
        raise ZipError("entry count %d != EOCD %d" % (len(entries), n_total))
    for ent in entries:
        if ent["lh_off"] + LOCAL_HEADER_FIXED + ent["csize"] > cd_off:
            raise ZipError("member %r extends into the central directory" % ent["name"])
    return entries, {"cd_off": cd_off, "cd_size": cd_size, "entries": n_total, "zip64": zip64}


def local_data_offset(lh, entry):
    """lh = bytes starting at the member's local header (>= 30 + name + extra).
    Returns the offset of compressed data relative to the local header start."""
    if len(lh) < LOCAL_HEADER_FIXED:
        raise ZipError("short local header")
    (sig, _v, flags, method, _mt, _md, _crc, _cs, _us, nlen, xlen) = struct.unpack_from(
        "<IHHHHHIIIHH", lh, 0)
    if sig != LH_SIG:
        raise ZipError("bad local header signature for %r" % entry["name"])
    if method != entry["method"]:
        raise ZipError("local/central method mismatch for %r" % entry["name"])
    if flags & 0x1:
        raise ZipError("encrypted member %r" % entry["name"])
    if len(lh) < LOCAL_HEADER_FIXED + nlen + xlen:
        raise ZipError("local header longer than fetched prefix for %r" % entry["name"])
    if bytes(lh[30:30 + nlen]) != entry["name_bytes"]:
        raise ZipError("local/central name mismatch for %r" % entry["name"])
    return LOCAL_HEADER_FIXED + nlen + xlen


def inflate_member(raw, entry):
    if len(raw) != entry["csize"]:
        raise ZipError("compressed size %d != %d for %r" % (len(raw), entry["csize"], entry["name"]))
    if entry["method"] == 8:
        d = zlib.decompressobj(-15)
        out = d.decompress(raw) + d.flush()
        if not d.eof or d.unused_data:
            raise ZipError("deflate stream not cleanly terminated for %r" % entry["name"])
    elif entry["method"] == 0:
        out = bytes(raw)
    else:
        raise ZipError("unsupported method %d for %r" % (entry["method"], entry["name"]))
    if len(out) != entry["usize"]:
        raise ZipError("inflated size %d != %d for %r" % (len(out), entry["usize"], entry["name"]))
    if zlib.crc32(out) & 0xFFFFFFFF != entry["crc32"]:
        raise ZipError("CRC32 mismatch for %r" % entry["name"])
    return out
