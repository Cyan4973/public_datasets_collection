"""Streaming double-inflate reader for one member of SPMD.zip (pure stdlib).

The downloaded file is the byte range [local header .. data descriptor] of the
outer member SPMD/DataLane.csv.zip. Its deflated data inflate to a small zip
file (DataLane.zip-like) whose single deflated member is DataLane.csv. Nothing
is written to disk: the outer raw-deflate stream feeds the inner raw-deflate
stream, which yields CSV bytes. CRC32 and sizes of both layers are checked
against the spec at the end; any mismatch raises.
"""
import struct
import zlib

LFH_SIG = 0x04034B50
DD_SIG = 0x08074B50
CDH_SIG = 0x02014B50
EOCD_SIG = 0x06054B50

READ_BLOCK = 4 << 20


class ZipError(RuntimeError):
    pass


def parse_local_header(buf, expect_name):
    """Return (header_len, flags, method) for a local file header at buf[0:]."""
    if len(buf) < 30:
        raise ZipError("short local header")
    sig, _ver, flags, method, _t, _d, _crc, _cs, _us, nl, el = struct.unpack("<IHHHHHIIIHH", buf[:30])
    if sig != LFH_SIG:
        raise ZipError(f"bad local header signature {sig:#x}")
    if len(buf) < 30 + nl + el:
        raise ZipError("short local header (name/extra)")
    name = buf[30:30 + nl].decode("cp437")
    if name != expect_name:
        raise ZipError(f"member name {name!r} != {expect_name!r}")
    if method != 8:
        raise ZipError(f"member {name!r} method {method} != 8 (deflate)")
    return 30 + nl + el, flags, method


def iter_csv_bytes(path, spec):
    """Yield inflated CSV byte chunks of the inner member; validate both layers.

    spec keys: outer_name, outer_csize, outer_usize, outer_crc, outer_dd (bool:
    a 16-byte data descriptor follows the data), inner_name, inner_usize,
    inner_crc.
    """
    with open(path, "rb") as fh:
        head = fh.read(65536)
        hlen, flags, _m = parse_local_header(head, spec["outer_name"])
        fh.seek(hlen)
        remaining = spec["outer_csize"]
        outer = zlib.decompressobj(-15)
        inner = None
        pending = b""          # inner bytes buffered until the inner local header is parsed
        outer_crc = 0
        outer_len = 0
        inner_crc = 0
        inner_len = 0
        inner_tail = b""       # inner bytes after the inner deflate stream (central directory)
        while remaining > 0:
            blk = fh.read(min(READ_BLOCK, remaining))
            if not blk:
                raise ZipError("truncated outer member data")
            remaining -= len(blk)
            ib = outer.decompress(blk)
            if remaining == 0:
                ib += outer.flush()
            if not ib:
                continue
            outer_crc = zlib.crc32(ib, outer_crc)
            outer_len += len(ib)
            if inner is None:
                pending += ib
                if len(pending) < 30:
                    continue
                nl, el = struct.unpack("<HH", pending[26:30])
                if len(pending) < 30 + nl + el:
                    continue
                ihlen, iflags, _ = parse_local_header(pending, spec["inner_name"])
                if iflags & 0x8:
                    raise ZipError("inner member unexpectedly uses a data descriptor")
                dcrc, _dcs, dus = struct.unpack("<III", pending[14:26])
                if dcrc != spec["inner_crc"] or dus != spec["inner_usize"] & 0xFFFFFFFF:
                    raise ZipError(f"inner local header declares CRC/usize {dcrc:#010x}/{dus}, "
                                   f"pinned {spec['inner_crc']:#010x}/{spec['inner_usize']}")
                inner = zlib.decompressobj(-15)
                ib = pending[ihlen:]
                pending = b""
            if inner.eof:
                inner_tail += ib
                continue
            out = inner.decompress(ib)
            if inner.eof:
                inner_tail += inner.unused_data
            if out:
                inner_crc = zlib.crc32(out, inner_crc)
                inner_len += len(out)
                yield out
        if not outer.eof:
            raise ZipError("outer deflate stream did not terminate")
        if outer.unused_data:
            raise ZipError("garbage after outer deflate stream")
        if inner is None or not inner.eof:
            raise ZipError("inner deflate stream did not terminate")
        if spec.get("outer_dd"):
            dd = fh.read(16)
            if len(dd) != 16:
                raise ZipError("missing data descriptor")
            sig, crc, cs, us = struct.unpack("<IIII", dd)
            if sig != DD_SIG or crc != spec["outer_crc"] or cs != spec["outer_csize"] & 0xFFFFFFFF \
                    or us != spec["outer_usize"] & 0xFFFFFFFF:
                raise ZipError(f"data descriptor mismatch sig={sig:#x} crc={crc:#x} cs={cs} us={us}")
        if fh.read(1):
            raise ZipError("unexpected bytes after outer member")
    if outer_len != spec["outer_usize"] or outer_crc != spec["outer_crc"]:
        raise ZipError(f"outer CRC/size mismatch: {outer_crc:#010x}/{outer_len} != "
                       f"{spec['outer_crc']:#010x}/{spec['outer_usize']}")
    if inner_len != spec["inner_usize"] or inner_crc != spec["inner_crc"]:
        raise ZipError(f"inner CRC/size mismatch: {inner_crc:#010x}/{inner_len} != "
                       f"{spec['inner_crc']:#010x}/{spec['inner_usize']}")
    # The inner zip must hold exactly one member: one central-directory header,
    # then an EOCD whose entry count is 1.
    if len(inner_tail) < 46 + 22 or struct.unpack("<I", inner_tail[:4])[0] != CDH_SIG:
        raise ZipError("inner central directory missing")
    e = inner_tail.rfind(struct.pack("<I", EOCD_SIG))
    if e < 0:
        raise ZipError("inner EOCD missing")
    entries = struct.unpack("<HH", inner_tail[e + 8:e + 12])
    if entries != (1, 1):
        raise ZipError(f"inner zip has {entries} entries, expected exactly 1")


def iter_lines(path, spec):
    """Yield complete CSV lines (bytes, without the newline or a trailing CR)."""
    rest = b""
    for chunk in iter_csv_bytes(path, spec):
        data = rest + chunk
        cut = data.rfind(b"\n")
        if cut < 0:
            rest = data
            continue
        rest = data[cut + 1:]
        for ln in data[:cut].split(b"\n"):
            if ln.endswith(b"\r"):
                ln = ln[:-1]
            yield ln
    if rest.endswith(b"\r"):
        rest = rest[:-1]
    if rest:
        yield rest


def real_spec():
    import pins
    return {
        "outer_name": pins.LANE_NAME, "outer_csize": pins.LANE_CSIZE,
        "outer_usize": pins.LANE_USIZE, "outer_crc": pins.LANE_CRC, "outer_dd": True,
        "inner_name": pins.INNER_NAME, "inner_usize": pins.INNER_USIZE,
        "inner_crc": pins.INNER_CRC,
    }
