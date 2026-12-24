#!/usr/bin/env python3
"""Minimal pure-stdlib HDF5 walker for the Pitarch et al. (2019) OC-CCI v4.0
Hue/FU/SD monthly NetCDF-4 files (PANGAEA 904266), working on sparse byte
ranges fetched by curl.

Supported subset (anything else is a hard error, never a guess):
  * superblock version 2 or 3 at file offset 0, 8-byte offsets and lengths,
    Jenkins lookup3 checksum verified;
  * version-2 object headers ("OHDR", continuation blocks "OCHK"), checksums
    verified;
  * compact group storage (link messages, hard links);
  * the FU dataset: datatype class 1 (IEEE float32 little-endian), dataspace
    1 x 4320 x 8640, fill value NaN, filter pipeline = deflate only, data
    layout version 3 chunked with a version-1 B-tree ("TREE") holding one
    chunk that covers the whole dataspace.

A month directory holds files r_<start>_<end>.bin, each the inclusive byte
range [start, end] of the upstream file. Walking raises Need(addr, n) when a
byte range is missing; download.sh fetches it and calls again.

Commands:
  selftest
  check-license META_TXT
  check-headers HEADERS START END FILE_BYTES ETAG
  need MONTH_DIR FILE_BYTES [--meta-only]   -> prints "START END" or "complete"
  describe MONTH_DIR FILE_BYTES             -> JSON (metadata + chunk position)
  check-month MONTH_DIR PINNED_TSV MONTH    -> full validation incl. value domain
"""
import hashlib
import json
import os
import re
import struct
import sys
import zlib
from array import array

UNDEF = 0xFFFFFFFFFFFFFFFF
SHAPE = (1, 4320, 8640)
NVALUES = SHAPE[0] * SHAPE[1] * SHAPE[2]
RAW_BYTES = NVALUES * 4
META_PAD = 8192
FU_MAX = 21
MISSING_U8 = 255


class Need(Exception):
    def __init__(self, addr, n, kind="meta"):
        super().__init__(f"need {n} bytes at {addr} ({kind})")
        self.addr, self.n, self.kind = addr, n, kind


class H5Error(Exception):
    pass


# --------------------------------------------------------------------------
# Jenkins lookup3 hashlittle (HDF5 H5_checksum_lookup3)
# --------------------------------------------------------------------------
def _rot(x, k):
    return ((x << k) | (x >> (32 - k))) & 0xFFFFFFFF


def lookup3(data, initval=0):
    length = len(data)
    a = b = c = (0xDEADBEEF + length + initval) & 0xFFFFFFFF
    M = 0xFFFFFFFF
    i = 0
    while length > 12:
        a = (a + int.from_bytes(data[i:i + 4], "little")) & M
        b = (b + int.from_bytes(data[i + 4:i + 8], "little")) & M
        c = (c + int.from_bytes(data[i + 8:i + 12], "little")) & M
        a = (a - c) & M; a ^= _rot(c, 4); c = (c + b) & M
        b = (b - a) & M; b ^= _rot(a, 6); a = (a + c) & M
        c = (c - b) & M; c ^= _rot(b, 8); b = (b + a) & M
        a = (a - c) & M; a ^= _rot(c, 16); c = (c + b) & M
        b = (b - a) & M; b ^= _rot(a, 19); a = (a + c) & M
        c = (c - b) & M; c ^= _rot(b, 4); b = (b + a) & M
        length -= 12
        i += 12
    if length == 0:
        return c
    tail = data[i:i + length] + bytes(12 - length)
    a = (a + int.from_bytes(tail[0:4], "little")) & M
    b = (b + int.from_bytes(tail[4:8], "little")) & M
    c = (c + int.from_bytes(tail[8:12], "little")) & M
    c ^= b; c = (c - _rot(b, 14)) & M
    a ^= c; a = (a - _rot(c, 11)) & M
    b ^= a; b = (b - _rot(a, 25)) & M
    c ^= b; c = (c - _rot(b, 16)) & M
    a ^= c; a = (a - _rot(c, 4)) & M
    b ^= a; b = (b - _rot(a, 14)) & M
    c ^= b; c = (c - _rot(b, 24)) & M
    return c


# --------------------------------------------------------------------------
# Sparse range store
# --------------------------------------------------------------------------
RANGE_RE = re.compile(r"^r_(\d+)_(\d+)\.bin$")


class Sparse:
    def __init__(self, ranges):
        self.ranges = sorted(ranges, key=lambda r: r[0])  # (start, bytes)

    @classmethod
    def from_dir(cls, path):
        ranges = []
        if os.path.isdir(path):
            for name in os.listdir(path):
                m = RANGE_RE.match(name)
                if not m:
                    continue
                start, end = int(m.group(1)), int(m.group(2))
                with open(os.path.join(path, name), "rb") as fh:
                    data = fh.read()
                if len(data) != end - start + 1:
                    raise H5Error(f"range file {name} has {len(data)} bytes, expected {end - start + 1}")
                ranges.append((start, data))
        return cls(ranges)

    def read(self, addr, n, kind="meta"):
        for start, data in self.ranges:
            if start <= addr and addr + n <= start + len(data):
                return data[addr - start:addr - start + n]
        raise Need(addr, n, kind)


# --------------------------------------------------------------------------
# HDF5 structures
# --------------------------------------------------------------------------
def u(b, off, size):
    return int.from_bytes(b[off:off + size], "little")


def parse_superblock(sp):
    head = sp.read(0, 48)
    if head[:8] != b"\x89HDF\r\n\x1a\n":
        raise H5Error("no HDF5 signature at offset 0")
    ver = head[8]
    if ver not in (2, 3):
        raise H5Error(f"superblock version {ver} unsupported (need 2/3)")
    if head[9] != 8 or head[10] != 8:
        raise H5Error("offset/length size must be 8")
    base, ext, eof, root = struct.unpack_from("<QQQQ", head, 12)
    if base != 0:
        raise H5Error("base address must be 0")
    if lookup3(head[:44]) != u(head, 44, 4):
        raise H5Error("superblock checksum mismatch")
    return {"version": ver, "eof": eof, "root": root, "ext": ext}


def _iter_messages(block, start, end, crt):
    hsize = 6 if crt else 4
    pos = start
    while pos + hsize <= end:
        mtype = block[pos]
        msize = u(block, pos + 1, 2)
        mflags = block[pos + 3]
        body = pos + hsize
        if body + msize > end:
            raise H5Error("object header message overruns its chunk")
        yield mtype, mflags, block[body:body + msize]
        pos = body + msize


def read_ohdr(sp, addr, want=None):
    """Return list of (type, flags, body) of a v2 object header, following
    continuation blocks only while some type in `want` is still missing."""
    pre = sp.read(addr, 6)
    if pre[:4] != b"OHDR":
        raise H5Error(f"no OHDR signature at {addr}")
    if pre[4] != 2:
        raise H5Error(f"object header version {pre[4]} unsupported")
    flags = pre[5]
    pos = 6
    if flags & 0x20:
        pos += 16
    if flags & 0x10:
        pos += 4
    szlen = 1 << (flags & 3)
    hdr = sp.read(addr, pos + szlen)
    chunk0 = u(hdr, pos, szlen)
    pos += szlen
    total = pos + chunk0 + 4
    block = sp.read(addr, total)
    if lookup3(block[:-4]) != u(block, total - 4, 4):
        raise H5Error(f"OHDR checksum mismatch at {addr}")
    crt = bool(flags & 0x04)
    msgs = list(_iter_messages(block, pos, pos + chunk0, crt))
    pending = [m for m in msgs if m[0] == 0x10]
    while pending:
        if want is not None and want.issubset({m[0] for m in msgs}):
            break
        _, _, body = pending.pop(0)
        caddr, clen = struct.unpack_from("<QQ", body, 0)
        cblk = sp.read(caddr, clen)
        if cblk[:4] != b"OCHK":
            raise H5Error(f"no OCHK signature at {caddr}")
        if lookup3(cblk[:-4]) != u(cblk, clen - 4, 4):
            raise H5Error(f"OCHK checksum mismatch at {caddr}")
        more = list(_iter_messages(cblk, 4, clen - 4, crt))
        msgs.extend(more)
        pending.extend(m for m in more if m[0] == 0x10)
    return msgs


def parse_link(body):
    if body[0] != 1:
        raise H5Error("link message version must be 1")
    fl = body[1]
    p = 2
    ltype = 0
    if fl & 0x08:
        ltype = body[p]; p += 1
    if fl & 0x04:
        p += 8
    if fl & 0x10:
        p += 1
    nlen_size = 1 << (fl & 3)
    nlen = u(body, p, nlen_size); p += nlen_size
    name = body[p:p + nlen].decode("utf-8", "replace"); p += nlen
    addr = u(body, p, 8) if ltype == 0 else None
    return name, ltype, addr


def root_links(sp, root):
    msgs = read_ohdr(sp, root, want=None)
    links = {}
    for mtype, _, body in msgs:
        if mtype == 0x06:
            name, ltype, addr = parse_link(body)
            links[name] = (ltype, addr)
        elif mtype == 0x02:
            fheap = u(body, 2 + (8 if body[1] & 1 else 0), 8)
            if fheap != UNDEF:
                raise H5Error("dense link storage (fractal heap) unsupported")
    return links


def parse_dataspace(b):
    ver, rank, fl = b[0], b[1], b[2]
    if ver == 1:
        off = 8
    elif ver == 2:
        off = 4
    else:
        raise H5Error(f"dataspace version {ver}")
    return tuple(u(b, off + 8 * i, 8) for i in range(rank))


def parse_datatype(b):
    cls, ver = b[0] & 0x0F, b[0] >> 4
    bf0 = b[1]
    size = u(b, 4, 4)
    if cls != 1 or size != 4:
        raise H5Error(f"datatype class {cls} size {size}: need float32")
    if bf0 & 0x01 or bf0 & 0x40:
        raise H5Error("datatype is not little-endian")
    props = struct.unpack_from("<HHBBBBI", b, 8)
    if props != (0, 32, 23, 8, 0, 23, 127):
        raise H5Error(f"float properties {props} are not IEEE binary32")
    return {"class": cls, "version": ver, "size": size}


def parse_fill(b):
    ver = b[0]
    if ver in (1, 2):
        defined = b[3]
        if not defined:
            return None
        size = u(b, 4, 4)
        return b[8:8 + size] if size else None
    if ver == 3:
        fl = b[1]
        if fl & 0x20:
            size = u(b, 2, 4)
            return b[6:6 + size]
        return None
    raise H5Error(f"fill value message version {ver}")


def parse_filters(b):
    ver, n = b[0], b[1]
    p = 8 if ver == 1 else 2
    out = []
    for _ in range(n):
        fid = u(b, p, 2); p += 2
        nlen = 0
        if ver == 1 or fid >= 256:
            nlen = u(b, p, 2); p += 2
        fflags = u(b, p, 2); p += 2
        nval = u(b, p, 2); p += 2
        if nlen:
            name = b[p:p + nlen].split(b"\0")[0].decode("ascii", "replace")
            p += (nlen + 7) // 8 * 8 if ver == 1 else nlen
        else:
            name = ""
        vals = [u(b, p + 4 * i, 4) for i in range(nval)]
        p += 4 * nval
        if ver == 1 and nval % 2:
            p += 4
        out.append({"id": fid, "name": name, "flags": fflags, "values": vals})
    return out


def parse_layout(b):
    ver = b[0]
    if ver != 3:
        raise H5Error(f"data layout version {ver} unsupported (need 3)")
    cls = b[1]
    if cls != 2:
        raise H5Error(f"data layout class {cls}: need chunked (2)")
    ndim = b[2]
    btree = u(b, 3, 8)
    dims = tuple(u(b, 11 + 4 * i, 4) for i in range(ndim))
    return {"btree": btree, "chunk_dims": dims[:-1], "element_size": dims[-1]}


def read_btree_chunks(sp, addr, rank):
    head = sp.read(addr, 24)
    if head[:4] != b"TREE":
        raise H5Error(f"no TREE signature at {addr}")
    ntype, level, used = head[4], head[5], u(head, 6, 2)
    if ntype != 1:
        raise H5Error("B-tree is not a raw-data-chunk tree")
    keysz = 8 + 8 * (rank + 1)
    body = sp.read(addr, 24 + used * (keysz + 8) + keysz)
    p = 24
    out = []
    for _ in range(used):
        csize = u(body, p, 4)
        fmask = u(body, p + 4, 4)
        offs = tuple(u(body, p + 8 + 8 * i, 8) for i in range(rank + 1))
        child = u(body, p + keysz, 8)
        p += keysz + 8
        if level == 0:
            out.append({"size": csize, "filter_mask": fmask, "offsets": offs[:rank], "addr": child})
        else:
            out.extend(read_btree_chunks(sp, child, rank))
    return out


def locate_fu(sp, file_bytes):
    sb = parse_superblock(sp)
    if sb["eof"] != file_bytes:
        raise H5Error(f"superblock eof {sb['eof']} != file size {file_bytes}")
    links = root_links(sp, sb["root"])
    for name in ("lat", "lon", "FU", "alfa", "z_SD"):
        if name not in links:
            raise H5Error(f"root group lacks '{name}' (links: {sorted(links)})")
    ltype, fu = links["FU"]
    if ltype != 0:
        raise H5Error("FU is not a hard link")
    want = {0x01, 0x03, 0x05, 0x0B, 0x08}
    msgs = read_ohdr(sp, fu, want=want)
    got = {}
    for mtype, _, body in msgs:
        if mtype in want and mtype not in got:
            got[mtype] = body
    missing = want - set(got)
    if missing:
        raise H5Error(f"FU header lacks messages {sorted(missing)}")
    shape = parse_dataspace(got[0x01])
    if shape != SHAPE:
        raise H5Error(f"FU dataspace {shape} != {SHAPE}")
    parse_datatype(got[0x03])
    fill = parse_fill(got[0x05])
    if fill is None or len(fill) != 4:
        raise H5Error("FU fill value undefined")
    fv = u(fill, 0, 4)
    if not ((fv & 0x7F800000) == 0x7F800000 and fv & 0x007FFFFF):
        raise H5Error(f"FU fill value 0x{fv:08x} is not NaN")
    filters = parse_filters(got[0x0B])
    if [f["id"] for f in filters] != [1]:
        raise H5Error(f"FU filter pipeline {filters} is not deflate-only")
    lay = parse_layout(got[0x08])
    if lay["chunk_dims"] != SHAPE or lay["element_size"] != 4:
        raise H5Error(f"FU chunking {lay} is not one full-field chunk")
    chunks = read_btree_chunks(sp, lay["btree"], len(SHAPE))
    if len(chunks) != 1:
        raise H5Error(f"FU has {len(chunks)} chunks, expected 1")
    ch = chunks[0]
    if ch["offsets"] != (0, 0, 0) or ch["filter_mask"] != 0:
        raise H5Error(f"unexpected chunk key {ch}")
    if ch["addr"] + ch["size"] > file_bytes or ch["size"] <= 0:
        raise H5Error("chunk lies outside the file")
    return {
        "superblock_version": sb["version"],
        "root_addr": sb["root"],
        "fu_ohdr_addr": fu,
        "btree_addr": lay["btree"],
        "deflate_level": filters[0]["values"][0] if filters[0]["values"] else None,
        "chunk_addr": ch["addr"],
        "chunk_bytes": ch["size"],
    }


def inflate_chunk(sp, info):
    comp = sp.read(info["chunk_addr"], info["chunk_bytes"], kind="chunk")
    raw = zlib.decompress(comp)
    if len(raw) != RAW_BYTES:
        raise H5Error(f"chunk inflated to {len(raw)} bytes, expected {RAW_BYTES}")
    return comp, raw


# --------------------------------------------------------------------------
# Value conversion: float32 (NaN or exact integer 0..21) -> uint8 (NaN -> 255)
# --------------------------------------------------------------------------
def _hi_table():
    """Map the high 16 bits of a float32 to its uint8 code, assuming the low 16
    bits are zero: integers 0..21 -> themselves, NaN -> 255, else -1."""
    tab = [-1] * 65536
    for k in range(FU_MAX + 1):
        bits = struct.unpack("<I", struct.pack("<f", float(k)))[0]
        assert bits & 0xFFFF == 0
        tab[bits >> 16] = k
    for hi in range(65536):
        if (hi & 0x7F80) == 0x7F80 and (hi & 0x007F):
            tab[hi] = MISSING_U8
    return tab


HI_TABLE = _hi_table()


def convert(raw):
    """Return (u8 bytes, histogram list[256]); raises H5Error on any value that
    is neither NaN nor an exact integer in 0..21."""
    halves = array("H")
    halves.frombytes(raw)
    if sys.byteorder != "little":
        halves.byteswap()
    lo = halves[0::2]
    hi = halves[1::2]
    if lo.count(0) == len(lo):
        codes = list(map(HI_TABLE.__getitem__, hi))
    else:
        codes = []
        for h, l in zip(hi, lo):
            if l == 0:
                codes.append(HI_TABLE[h])
            elif (h & 0x7F80) == 0x7F80:
                codes.append(MISSING_U8)  # NaN with low mantissa bits set
            else:
                codes.append(-1)
    try:
        out = bytes(codes)
    except ValueError:
        bad = next(i for i, c in enumerate(codes) if c < 0)
        val = struct.unpack_from("<f", raw, 4 * bad)[0]
        raise H5Error(f"value {val!r} at flat index {bad} is neither NaN nor an integer 0..{FU_MAX}")
    hist = [out.count(bytes([k])) for k in range(256)]
    if sum(hist[:FU_MAX + 1]) + hist[MISSING_U8] != len(out):
        raise H5Error("histogram does not cover all values")
    return out, hist


# --------------------------------------------------------------------------
# Synthetic self-test: write a tiny file with the same structures
# --------------------------------------------------------------------------
def _msg(mtype, body, flags=0):
    return bytes([mtype]) + struct.pack("<H", len(body)) + bytes([flags]) + b"\0\0" + body


def _ohdr(msgs, gap=0):
    body = b"".join(msgs) + bytes(gap)
    hdr = b"OHDR" + bytes([2, 0x0D]) + struct.pack("<H", len(body)) + body
    return hdr + struct.pack("<I", lookup3(hdr))


def _link(name, addr):
    nb = name.encode()
    return bytes([1, 0x04]) + struct.pack("<Q", 0) + bytes([len(nb)]) + nb + struct.pack("<Q", addr)


def build_synthetic(values, shape, level=4, ochk=False):
    """Build an HDF5-like byte string with root links and a FU dataset."""
    raw = struct.pack("<%df" % len(values), *values)
    comp = zlib.compress(raw, level)
    rank = len(shape)
    root_addr = 48
    names = ["lat", "lon", "time", "crs", "alfa", "FU", "z_SD"]
    # placeholder layout: root, FU ohdr, (ochk), tree, chunk; addresses resolved iteratively
    linkinfo = bytes([0, 0]) + struct.pack("<QQ", UNDEF, UNDEF)
    dummy = {n: 0 for n in names}

    def root_bytes(addrs):
        msgs = [_msg(0x02, linkinfo)] + [_msg(0x06, _link(n, addrs[n])) for n in names]
        return _ohdr(msgs, gap=3)

    root_len = len(root_bytes(dummy))
    fu_addr = root_addr + root_len + 16
    ds = bytes([1, rank, 0, 0]) + bytes(4) + b"".join(struct.pack("<Q", d) for d in shape)
    dt = bytes([0x11, 0x20, 0x1F, 0x00]) + struct.pack("<I", 4) + struct.pack("<HHBBBBI", 0, 32, 23, 8, 0, 23, 127)
    fill = bytes([2, 3, 2, 1]) + struct.pack("<I", 4) + struct.pack("<I", 0xFFC00000)
    flt = bytes([1, 1]) + bytes(6) + struct.pack("<HHHH", 1, 8, 1, 1) + b"deflate\0" + struct.pack("<I", level) + bytes(4)

    def fu_bytes(tree, ochk_addr):
        lay = bytes([3, 2, rank + 1]) + struct.pack("<Q", tree) + b"".join(struct.pack("<I", d) for d in shape) + struct.pack("<I", 4)
        if ochk:
            msgs = [_msg(0x01, ds), _msg(0x03, dt), _msg(0x10, struct.pack("<QQ", ochk_addr, 0))]
            return msgs, lay
        return [_msg(0x01, ds), _msg(0x03, dt), _msg(0x05, fill), _msg(0x0B, flt), _msg(0x08, lay)], lay

    def ochk_bytes(lay):
        body = b"OCHK" + _msg(0x05, fill) + _msg(0x0B, flt) + _msg(0x08, lay)
        return body + struct.pack("<I", lookup3(body))

    # fixed sizes
    msgs0, lay0 = fu_bytes(0, 0)
    ochk_len = len(ochk_bytes(lay0)) if ochk else 0
    if ochk:
        msgs0 = [m for m in msgs0]
        msgs0[-1] = _msg(0x10, struct.pack("<QQ", 0, ochk_len))
    fu_len = len(_ohdr(msgs0, gap=0))
    ochk_addr = fu_addr + fu_len + 8
    tree_addr = (ochk_addr + ochk_len + 8) if ochk else ochk_addr
    keysz = 8 + 8 * (rank + 1)
    tree_len = 24 + keysz + 8 + keysz
    chunk_addr = tree_addr + tree_len + 32
    eof = chunk_addr + len(comp) + 64
    addrs = {n: 0 for n in names}
    addrs["FU"] = fu_addr
    msgs, lay = fu_bytes(tree_addr, ochk_addr)
    if ochk:
        msgs[-1] = _msg(0x10, struct.pack("<QQ", ochk_addr, ochk_len))
    tree = b"TREE" + bytes([1, 0]) + struct.pack("<H", 1) + struct.pack("<QQ", UNDEF, UNDEF)
    tree += struct.pack("<II", len(comp), 0) + bytes(8 * (rank + 1)) + struct.pack("<Q", chunk_addr)
    tree += struct.pack("<II", 0, 0) + b"".join(struct.pack("<Q", d) for d in shape) + struct.pack("<Q", 0)
    buf = bytearray(b"\xaa" * eof)
    sb = b"\x89HDF\r\n\x1a\n" + bytes([2, 8, 8, 0]) + struct.pack("<QQQQ", 0, UNDEF, eof, root_addr)
    buf[0:48] = sb + struct.pack("<I", lookup3(sb))
    rb = root_bytes(addrs)
    buf[root_addr:root_addr + len(rb)] = rb
    fb = _ohdr(msgs)
    assert len(fb) == fu_len
    buf[fu_addr:fu_addr + fu_len] = fb
    if ochk:
        ob = ochk_bytes(lay)
        buf[ochk_addr:ochk_addr + len(ob)] = ob
    buf[tree_addr:tree_addr + len(tree)] = tree
    buf[chunk_addr:chunk_addr + len(comp)] = comp
    return bytes(buf), {"fu": fu_addr, "tree": tree_addr, "chunk": chunk_addr, "comp": len(comp)}


def _walk_with_needs(blob, meta_pad, shape):
    """Simulate download.sh: start empty, satisfy Need requests from blob."""
    ranges = []
    rounds = 0
    while True:
        rounds += 1
        if rounds > 20:
            raise AssertionError("too many rounds")
        sp = Sparse(ranges)
        try:
            info = locate_fu_generic(sp, len(blob), shape)
            comp, raw = sp.read(info["chunk_addr"], info["chunk_bytes"], kind="chunk"), None
            return info, comp, rounds
        except Need as nd:
            start, end = need_range(nd, len(blob), meta_pad)
            ranges.append((start, blob[start:end + 1]))


def need_range(nd, file_bytes, meta_pad=META_PAD):
    if nd.kind == "chunk":
        return nd.addr, nd.addr + nd.n - 1
    end = min(nd.addr + max(nd.n, meta_pad), file_bytes) - 1
    return nd.addr, end


def locate_fu_generic(sp, file_bytes, shape):
    global SHAPE
    saved = SHAPE
    SHAPE = shape
    try:
        return locate_fu(sp, file_bytes)
    finally:
        SHAPE = saved


def selftest():
    # lookup3 reference vectors (Bob Jenkins' lookup3.c driver5)
    assert lookup3(b"") == 0xDEADBEEF
    assert lookup3(b"Four score and seven years ago") == 0x17770551
    assert lookup3(b"Four score and seven years ago", 1) == 0xCD628161
    nan = float("nan")
    shape = (1, 6, 10)
    vals = [nan if (i % 7 == 3) else float(i % 22) for i in range(60)]
    for ochk in (False, True):
        blob, pos = build_synthetic(vals, shape, ochk=ochk)
        for pad in (16, 64, 8192):
            info, comp, rounds = _walk_with_needs(blob, pad, shape)
            assert info["chunk_addr"] == pos["chunk"] and info["chunk_bytes"] == pos["comp"], (info, pos)
            assert info["fu_ohdr_addr"] == pos["fu"] and info["btree_addr"] == pos["tree"]
            raw = zlib.decompress(comp)
            out, hist = convert(raw)
            exp = bytes(255 if v != v else int(v) for v in vals)
            assert out == exp, (out, exp)
            assert hist[255] == sum(1 for v in vals if v != v)
    # corrupted checksum must fail
    blob, pos = build_synthetic(vals, shape)
    bad = bytearray(blob)
    bad[pos["fu"] + 10] ^= 0xFF
    try:
        _walk_with_needs(bytes(bad), 8192, shape)
        raise AssertionError("corruption not detected")
    except H5Error:
        pass
    # conversion rejects non-integers, out-of-range and infinities
    for badv in (0.5, 22.0, -1.0, float("inf"), 255.0):
        raw = struct.pack("<3f", 1.0, badv, nan)
        try:
            convert(raw)
            raise AssertionError(f"accepted {badv}")
        except H5Error:
            pass
    # NaN with nonzero low mantissa bits is accepted as missing
    raw = struct.pack("<3I", 0x7FC00001, 0x41A80000, 0xFFFFFFFF)
    out, _ = convert(raw)
    assert out == bytes([255, 21, 255]), out
    print("fu_h5 selftest ok")


# --------------------------------------------------------------------------
# CLI helpers
# --------------------------------------------------------------------------
def check_license(path):
    txt = open(path, encoding="utf-8", errors="replace").read()
    if "License:\tCreative Commons Attribution 4.0 International (CC-BY-4.0)" not in txt:
        raise SystemExit("FATAL: PANGAEA 904266 metadata does not state CC-BY-4.0")
    if "Pitarch" not in txt or "Forel-Ule" not in txt:
        raise SystemExit("FATAL: metadata is not PANGAEA 904266 (Pitarch et al., Forel-Ule)")
    n = len(re.findall(r"ESACCI-OC-L3S-MERGED-1M_MONTHLY_4km_GEO_PML_Hue_FU_SD-\d{6}-fv4\.0\.nc\tNC", txt))
    if n != 256:
        raise SystemExit(f"FATAL: metadata lists {n} monthly NetCDF files, expected 256")
    print("license ok: CC-BY-4.0; 256 monthly files listed")


def check_headers(path, start, end, file_bytes, etag):
    txt = open(path, encoding="latin-1").read()
    blocks = [b for b in re.split(r"\r?\n\r?\n", txt) if b.strip()]
    last = blocks[-1]
    status = last.splitlines()[0]
    if " 206" not in status:
        raise SystemExit(f"FATAL: status '{status}' is not 206")
    hdr = {}
    for line in last.splitlines()[1:]:
        if ":" in line:
            k, v = line.split(":", 1)
            hdr[k.strip().lower()] = v.strip()
    cr = hdr.get("content-range", "")
    want = f"bytes {start}-{end}/{file_bytes}"
    if cr != want:
        raise SystemExit(f"FATAL: Content-Range '{cr}' != '{want}'")
    if hdr.get("etag", "").strip('"') != etag.strip('"'):
        raise SystemExit(f"FATAL: ETag {hdr.get('etag')} != pinned {etag}")


def load_pinned(path):
    rows = {}
    with open(path, encoding="utf-8") as fh:
        head = fh.readline().rstrip("\n").split("\t")
        for line in fh:
            if not line.strip():
                continue
            rec = dict(zip(head, line.rstrip("\n").split("\t")))
            rows[rec["month"]] = rec
    return rows


def check_month(mdir, pinned_path, month):
    rec = load_pinned(pinned_path)[month]
    fb = int(rec["file_bytes"])
    sp = Sparse.from_dir(mdir)
    info = locate_fu(sp, fb)
    for key in ("fu_ohdr_addr", "btree_addr", "chunk_addr", "chunk_bytes"):
        if info[key] != int(rec[key]):
            raise H5Error(f"{month}: {key} {info[key]} != pinned {rec[key]}")
    comp, raw = inflate_chunk(sp, info)
    sha = hashlib.sha256(comp).hexdigest()
    if rec.get("chunk_sha256", "-") not in ("-", "", sha):
        raise H5Error(f"{month}: chunk sha256 {sha} != pinned {rec['chunk_sha256']}")
    out, hist = convert(raw)
    valid = len(out) - hist[MISSING_U8]
    if valid < 1_000_000:
        raise H5Error(f"{month}: only {valid} valid FU pixels")
    distinct = sum(1 for k in range(FU_MAX + 1) if hist[k])
    if distinct < 10:
        raise H5Error(f"{month}: only {distinct} distinct FU classes")
    print(f"{month} ok chunk={info['chunk_bytes']} sha256={sha} missing={hist[MISSING_U8] / len(out):.4f} distinct={distinct}")
    return sha


def main(argv):
    if not argv:
        raise SystemExit(__doc__)
    cmd = argv[0]
    if cmd == "selftest":
        selftest()
    elif cmd == "check-license":
        check_license(argv[1])
    elif cmd == "check-headers":
        check_headers(argv[1], int(argv[2]), int(argv[3]), int(argv[4]), argv[5])
    elif cmd == "need":
        mdir, fb = argv[1], int(argv[2])
        meta_only = "--meta-only" in argv[3:]
        sp = Sparse.from_dir(mdir)
        try:
            info = locate_fu(sp, fb)
            if not meta_only:
                sp.read(info["chunk_addr"], info["chunk_bytes"], kind="chunk")
            print("complete")
        except Need as nd:
            s, e = need_range(nd, fb)
            print(f"{s} {e}")
    elif cmd == "describe":
        sp = Sparse.from_dir(argv[1])
        print(json.dumps(locate_fu(sp, int(argv[2])), sort_keys=True))
    elif cmd == "check-month":
        check_month(argv[1], argv[2], argv[3])
    else:
        raise SystemExit(f"unknown command {cmd}")


if __name__ == "__main__":
    try:
        main(sys.argv[1:])
    except (H5Error, Need) as exc:
        print(f"FATAL: {exc}", file=sys.stderr)
        sys.exit(1)
