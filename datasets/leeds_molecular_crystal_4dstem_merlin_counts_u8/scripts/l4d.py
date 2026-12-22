#!/usr/bin/env python3
"""Pure-standard-library helpers for the Leeds molecular-crystal 4D-STEM recipe.

The upstream objects are HyperSpy HDF5 files (``*_binned2.hdf5``) stored as
deflate members inside four large zips on archive.researchdata.leeds.ac.uk.
The recipe never downloads whole members: it keeps a byte-range *prefix* of
each zip member (local header + the first part of its deflate stream), which
inflates to a prefix of the HDF5 file.  HyperSpy/h5py wrote the dataset chunks
in raster order (nav_y, nav_x), and the version-1 B-tree leaf nodes of the
chunk index are allocated between the chunks and linked by left/right sibling
pointers, so the leaf chain that indexes an early chunk-row sits inside such a
prefix even though the root's children do not.

Supported HDF5 subset (anything else raises ``H5Error``):

* superblock version 0, 8-byte offsets/lengths, base address 0
* symbol-table groups (B-tree type 0 + local heap + SNOD), v1 object headers
  with continuation messages
* dataspace v1/v2, datatype class 0 (fixed point) unsigned 8-bit
* layout v3 chunked with a v1 B-tree (type 1) chunk index
* filter pipeline v1/v2 holding only shuffle (2) and deflate (1)

Selection constants (fixed for every scan):

* dataset ``/Experiments/__unnamed__/data`` of shape (255, 255, 257, 257) u8,
  chunk (2, 4, 257, 257)
* the chunk-row whose nav_y offset is ``TARGET_NAV_Y`` = 32, i.e. the two
  complete raster lines nav_y = 32 and 33, all 255 nav_x positions, as 64
  chunks with nav_x offsets 0, 4, ..., 252 (the last chunk is padded past
  nav_x = 254 and only its first 3 nav_x planes are kept)
"""
from __future__ import annotations

import hashlib
import struct
import zlib

SIGNATURE = b"\x89HDF\r\n\x1a\n"
UNDEF = 0xFFFFFFFFFFFFFFFF

SHAPE = (255, 255, 257, 257)
CHUNK = (2, 4, 257, 257)
NAV_Y, NAV_X, DET_Y, DET_X = SHAPE
FRAME = DET_Y * DET_X                      # 66,049 detector pixels
CHUNK_BYTES = CHUNK[0] * CHUNK[1] * FRAME  # 528,392
TARGET_NAV_Y = 32
ROWS_KEPT = CHUNK[0]                       # nav_y = 32 and 33
TARGET_X_OFFSETS = tuple(range(0, NAV_X, CHUNK[1]))  # 0..252, 64 chunks
SAMPLE_BYTES = ROWS_KEPT * NAV_X * FRAME   # 33,684,990
DATASET_PATH = ("Experiments", "__unnamed__", "data")
NDIMS_KEY = len(SHAPE) + 1                 # chunk keys carry rank+1 offsets
KEY_SIZE = 8 + 8 * NDIMS_KEY               # 48
MAX_COUNT = 252                            # 2x2 binning of 6-bit counters (4 x 63)
GAP_INDEX = 128                            # binned detector cross gap row/column

FILTER_DEFLATE = 1
FILTER_SHUFFLE = 2


class H5Error(ValueError):
    pass


class PrefixShort(Exception):
    """The inflated prefix does not yet reach the bytes a decision needs."""


# ----------------------------------------------------------------------- zip
def parse_eocd(tail: bytes, tail_start: int, zip_size: int) -> tuple[int, int, int]:
    i = tail.rfind(b"PK\x05\x06")
    if i < 0:
        raise ValueError("no end-of-central-directory record in zip tail")
    _sig, disk, cd_disk, n_disk, n_total, cd_size, cd_off, clen = struct.unpack_from("<IHHHHIIH", tail, i)
    if tail_start + i + 22 + clen != zip_size:
        raise ValueError("EOCD comment does not end at the end of the zip")
    if disk != 0 or cd_disk != 0 or n_disk != n_total:
        raise ValueError("multi-disk zip is not supported")
    if 0xFFFFFFFF in (cd_size, cd_off) or n_total == 0xFFFF:
        j = tail.rfind(b"PK\x06\x06")
        if j < 0:
            raise ValueError("zip64 EOCD expected but missing")
        n_total, cd_size, cd_off = struct.unpack_from("<QQQ", tail, j + 32)
    return cd_off, cd_size, n_total


def parse_central_directory(cd: bytes, n_entries: int) -> list[dict]:
    out = []
    p = 0
    for _ in range(n_entries):
        if cd[p:p + 4] != b"PK\x01\x02":
            raise ValueError(f"bad central directory entry signature at {p}")
        (_vm, _vn, flags, method, _mt, _md, crc, csize, usize, nlen, elen, clen,
         _ds, _ia, _ea, lho) = struct.unpack_from("<HHHHHHIIIHHHHHII", cd, p + 4)
        name = cd[p + 46:p + 46 + nlen].decode("utf-8")
        extra = cd[p + 46 + nlen:p + 46 + nlen + elen]
        q = 0
        while q + 4 <= len(extra):
            hid, hlen = struct.unpack_from("<HH", extra, q)
            if hid == 1:
                body = extra[q + 4:q + 4 + hlen]
                r = 0
                if usize == 0xFFFFFFFF:
                    usize = struct.unpack_from("<Q", body, r)[0]; r += 8
                if csize == 0xFFFFFFFF:
                    csize = struct.unpack_from("<Q", body, r)[0]; r += 8
                if lho == 0xFFFFFFFF:
                    lho = struct.unpack_from("<Q", body, r)[0]; r += 8
            q += 4 + hlen
        out.append({"name": name, "flags": flags, "method": method, "crc32": crc,
                    "compressed_size": csize, "uncompressed_size": usize, "local_header_offset": lho})
        p += 46 + nlen + elen + clen
    if p != len(cd):
        raise ValueError(f"central directory parse consumed {p} of {len(cd)} bytes")
    return out


def parse_local_header(buf: bytes, member: str, crc: int, csize: int, usize: int) -> int:
    """Validate a zip local header against the pinned central-directory values.

    Returns the offset (within ``buf``) where the deflate stream starts.
    """
    if len(buf) < 30 or buf[:4] != b"PK\x03\x04":
        raise ValueError("missing local file header signature")
    _ver, flags, method, _t, _d, lcrc, lcs, lus, nlen, elen = struct.unpack_from("<HHHHHIIIHH", buf, 4)
    name = buf[30:30 + nlen].decode("utf-8")
    if name != member:
        raise ValueError(f"local header names {name!r}, expected {member!r}")
    if method != 8:
        raise ValueError(f"member compression method {method} != 8 (deflate)")
    if flags & 0x08:
        raise ValueError("member uses a data descriptor; local header sizes not authoritative")
    if (lcrc, lcs, lus) != (crc, csize, usize):
        raise ValueError(f"local header crc/sizes {(lcrc, lcs, lus)} != pinned {(crc, csize, usize)}")
    return 30 + nlen + elen


def inflate_prefix(zprefix: bytes, member: str, crc: int, csize: int, usize: int) -> bytes:
    """Inflate the deflate stream of a member prefix (may stop mid-stream)."""
    start = parse_local_header(zprefix, member, crc, csize, usize)
    stream = zprefix[start:]
    if len(stream) > csize:
        raise ValueError("prefix extends past the end of the member's deflate stream")
    dec = zlib.decompressobj(-15)
    out = dec.decompress(stream)
    if dec.eof and len(out) != usize:
        raise ValueError("member deflate stream ended at the wrong length")
    if len(out) > usize:
        raise ValueError("inflated prefix longer than the member")
    return out


# ---------------------------------------------------------------------- hdf5
class Prefix:
    """Random access into an HDF5 file prefix whose full length is ``full_size``."""

    def __init__(self, buf: bytes, full_size: int):
        self.buf = buf
        self.full_size = full_size

    def read(self, addr: int, n: int) -> bytes:
        if addr < 0 or n < 0 or addr + n > self.full_size:
            raise H5Error(f"read [{addr},{addr + n}) outside HDF5 file of {self.full_size} bytes")
        if addr + n > len(self.buf):
            raise PrefixShort(f"need byte {addr + n}, prefix has {len(self.buf)}")
        return self.buf[addr:addr + n]


def superblock(f: Prefix) -> tuple[int, int, int]:
    h = f.read(0, 96)
    if h[:8] != SIGNATURE:
        raise H5Error("missing HDF5 signature")
    sb_v, fs_v, root_v, _r, sh_v, osize, lsize = struct.unpack_from("<7B", h, 8)
    if (sb_v, fs_v, root_v, sh_v, osize, lsize) != (0, 0, 0, 0, 8, 8):
        raise H5Error(f"unsupported superblock {(sb_v, fs_v, root_v, sh_v, osize, lsize)}")
    base, _free, eof, _drv = struct.unpack_from("<4Q", h, 24)
    if base != 0:
        raise H5Error("nonzero base address")
    if eof != f.full_size:
        raise H5Error(f"superblock EOF {eof} != member size {f.full_size}")
    _no, root_oh, cache, _res = struct.unpack_from("<QQII", h, 56)
    return root_oh, cache, eof


def object_header(f: Prefix, addr: int) -> list[tuple[int, int, bytes]]:
    pre = f.read(addr, 16)
    ver, _r, nmsg, _refs, hsize = struct.unpack_from("<BBHII", pre, 0)
    if ver != 1:
        raise H5Error(f"object header v{ver} at {addr} (expected 1)")
    blocks = [(addr + 16, hsize)]
    msgs: list[tuple[int, int, bytes]] = []
    seen = set()
    while blocks and len(msgs) < nmsg:
        start, size = blocks.pop(0)
        if (start, size) in seen:
            raise H5Error("continuation loop")
        seen.add((start, size))
        blk = f.read(start, size)
        pos = 0
        while pos + 8 <= size and len(msgs) < nmsg:
            mtype, msize, mflags = struct.unpack_from("<HHB", blk, pos)
            body = blk[pos + 8:pos + 8 + msize]
            if len(body) != msize:
                raise H5Error("truncated object header message")
            msgs.append((mtype, mflags, body))
            if mtype == 0x10:
                blocks.append(struct.unpack_from("<QQ", body, 0))
            pos += 8 + msize
    if len(msgs) != nmsg:
        raise H5Error(f"object header {addr}: {len(msgs)} of {nmsg} messages")
    return msgs


def group_children(f: Prefix, oh_addr: int) -> list[tuple[str | None, int]]:
    """Return (name, object header address) for every member of a symbol-table group.

    Names come from the group's local heap.  h5py relocates a heap's data
    segment to the end of the file when it grows; in that case the names are
    outside the prefix and are returned as None (callers then identify members
    structurally).
    """
    stab = [b for t, _fl, b in object_header(f, oh_addr) if t == 0x11]
    if len(stab) != 1:
        raise H5Error(f"object {oh_addr} is not a symbol-table group")
    btree, heap = struct.unpack_from("<QQ", stab[0], 0)
    hh = f.read(heap, 32)
    if hh[:4] != b"HEAP" or hh[4] != 0:
        raise H5Error("bad local heap")
    dsize, _free, daddr = struct.unpack_from("<QQQ", hh, 8)
    try:
        hdata = f.read(daddr, dsize)
    except PrefixShort:
        hdata = None
    out: list[tuple[str | None, int]] = []

    def walk(node: int, depth: int) -> None:
        if depth > 8:
            raise H5Error("group B-tree too deep")
        head = f.read(node, 24)
        if head[:4] != b"TREE" or head[4] != 0:
            raise H5Error(f"bad group B-tree node at {node}")
        level, used = head[5], struct.unpack_from("<H", head, 6)[0]
        body = f.read(node + 24, (2 * used + 1) * 8)
        for i in range(used):
            child = struct.unpack_from("<Q", body, 8 + 16 * i)[0]
            if level:
                walk(child, depth + 1)
                continue
            sn = f.read(child, 8)
            if sn[:4] != b"SNOD" or sn[4] != 1:
                raise H5Error(f"bad SNOD at {child}")
            nsym = struct.unpack_from("<H", sn, 6)[0]
            tab = f.read(child + 8, 40 * nsym)
            for k in range(nsym):
                noff, oh, _c, _r = struct.unpack_from("<QQII", tab, 40 * k)
                name = None
                if hdata is not None:
                    end = hdata.find(b"\x00", noff)
                    name = hdata[noff:end].decode("ascii")
                out.append((name, oh))

    walk(btree, 0)
    return out


def group_links(f: Prefix, oh_addr: int) -> dict[str, int]:
    links: dict[str, int] = {}
    for name, oh in group_children(f, oh_addr):
        if name is None:
            raise PrefixShort(f"group {oh_addr} names are outside the prefix")
        if name in links:
            raise H5Error(f"duplicate link {name!r}")
        links[name] = oh
    return links


def parse_filters(body: bytes) -> list[int]:
    ver, n = body[0], body[1]
    ids = []
    if ver == 1:
        pos = 8
        for _ in range(n):
            fid, nlen, _fl, nval = struct.unpack_from("<HHHH", body, pos)
            pos += 8 + nlen + 4 * nval + (4 if nval % 2 else 0)
            ids.append(fid)
    elif ver == 2:
        pos = 2
        for _ in range(n):
            fid = struct.unpack_from("<H", body, pos)[0]
            pos += 2
            nlen = 0
            if fid >= 256:
                nlen = struct.unpack_from("<H", body, pos)[0]
                pos += 2
            _fl, nval = struct.unpack_from("<HH", body, pos)
            pos += 4 + nlen + 4 * nval
            ids.append(fid)
    else:
        raise H5Error(f"filter pipeline v{ver}")
    return ids


def dataset_info(f: Prefix) -> dict:
    """Locate /Experiments/__unnamed__/data and check shape, dtype, layout, filters."""
    root_oh, _cache, _eof = superblock(f)
    addr = root_oh
    for part in DATASET_PATH[:-1]:
        links = group_links(f, addr)
        if part not in links:
            raise H5Error(f"group {part!r} missing (have {sorted(links)})")
        addr = links[part]
    children = group_children(f, addr)
    named = {n: oh for n, oh in children if n is not None}
    if named:
        if DATASET_PATH[-1] not in named:
            raise H5Error(f"dataset 'data' missing (have {sorted(named)})")
        ds_addr = named[DATASET_PATH[-1]]
        how = "name"
    else:
        # Heap names relocated past the prefix: the dataset is the unique
        # in-prefix child whose object header carries a dataspace and a
        # chunked layout message (the others are HyperSpy axis/metadata groups).
        cands = []
        for _n, oh in children:
            try:
                types = {t for t, _fl, _b in object_header(f, oh)}
            except PrefixShort:
                continue
            if 0x01 in types and 0x08 in types:
                cands.append(oh)
        if len(cands) != 1:
            raise H5Error(f"expected one dataset child of __unnamed__, found {cands}")
        ds_addr = cands[0]
        how = "structure"
    shape = dtype = layout = None
    filters: list[int] = []
    for mtype, mflags, body in object_header(f, ds_addr):
        if mflags & 0x02:
            raise H5Error("shared message not supported")
        if mtype == 0x01:
            ver, rank, _fl = body[0], body[1], body[2]
            pos = 8 if ver == 1 else 4
            shape = struct.unpack_from(f"<{rank}Q", body, pos)
        elif mtype == 0x03:
            cls, ver = body[0] & 0x0F, body[0] >> 4
            size = struct.unpack_from("<I", body, 4)[0]
            dtype = (cls, ver, body[1] & 0x09, size)
        elif mtype == 0x08:
            if body[0] != 3 or body[1] != 2:
                raise H5Error(f"layout v{body[0]} class {body[1]} (need v3 chunked)")
            nd = body[2]
            btree = struct.unpack_from("<Q", body, 3)[0]
            dims = struct.unpack_from(f"<{nd}I", body, 11)
            layout = (btree, dims)
        elif mtype == 0x0B:
            filters = parse_filters(body)
    if tuple(shape or ()) != SHAPE:
        raise H5Error(f"dataspace {shape} != {SHAPE}")
    if dtype is None or dtype[0] != 0 or dtype[2] != 0 or dtype[3] != 1:
        raise H5Error(f"datatype {dtype} is not little-endian unsigned 8-bit fixed point")
    if layout is None or tuple(layout[1]) != CHUNK + (1,):
        raise H5Error(f"chunk dims {layout and layout[1]} != {CHUNK + (1,)}")
    if not filters or filters[-1] != FILTER_DEFLATE or any(x not in (FILTER_DEFLATE, FILTER_SHUFFLE) for x in filters):
        raise H5Error(f"filter pipeline {filters} is not [shuffle,] deflate")
    return {"dataset_object_header": ds_addr, "btree_root": layout[0], "filters": filters,
            "dataset_located_by": how, "group_children": len(children)}


def _leaf_at(f: Prefix, addr: int) -> tuple[int, int, list[tuple[int, int, tuple[int, ...], int]]]:
    head = f.read(addr, 24)
    if head[:4] != b"TREE":
        raise H5Error(f"missing TREE signature at {addr}")
    ntype, level, used = head[4], head[5], struct.unpack_from("<H", head, 6)[0]
    if ntype != 1 or level != 0 or not 1 <= used <= 64:
        raise H5Error(f"node at {addr} is not a chunk leaf (type {ntype} level {level} used {used})")
    left, right = struct.unpack_from("<QQ", head, 8)
    body = f.read(addr + 24, used * (KEY_SIZE + 8) + KEY_SIZE)
    entries = []
    pos = 0
    for _ in range(used):
        size, mask = struct.unpack_from("<II", body, pos)
        offs = struct.unpack_from(f"<{NDIMS_KEY}Q", body, pos + 8)
        child = struct.unpack_from("<Q", body, pos + KEY_SIZE)[0]
        entries.append((size, mask, offs, child))
        pos += KEY_SIZE + 8
    return left, right, entries


def _check_entry(offs: tuple[int, ...], size: int, child: int, full_size: int) -> None:
    y, x, a, b, e = offs
    if y % CHUNK[0] or x % CHUNK[1] or (a, b, e) != (0, 0, 0) or y >= NAV_Y or x >= NAV_X:
        raise H5Error(f"chunk key offsets {offs} are off the chunk grid")
    if not 0 < size <= CHUNK_BYTES + 1024 or child + size > full_size:
        raise H5Error(f"chunk at {child} size {size} implausible")


def target_chunks_by_chain(f: Prefix, scan_hint: int = 0) -> dict[int, tuple[int, int, int]]:
    """Walk the leaf chain from the leftmost leaf; return {nav_x_off: (addr, size, mask)}.

    The leftmost leaf is the unique leaf node with left sibling UNDEF whose
    first key is the all-zero offset; it is located by signature search and
    then validated structurally.  Raises PrefixShort if the chain or a target
    chunk runs past the prefix.
    """
    buf = f.buf
    first = None
    i = buf.find(b"TREE", scan_hint)
    while i >= 0:
        try:
            left, _right, ents = _leaf_at(f, i)
            if left == UNDEF and ents[0][2] == (0, 0, 0, 0, 0):
                if first is not None:
                    raise H5Error(f"two leftmost chunk leaves ({first}, {i})")
                first = i
        except (H5Error, PrefixShort):
            pass
        i = buf.find(b"TREE", i + 4)
    if first is None:
        raise PrefixShort("leftmost chunk leaf not in prefix yet")
    found: dict[int, tuple[int, int, int]] = {}
    node, prev, last_key = first, UNDEF, None
    visited = set()
    while True:
        if node in visited:
            raise H5Error("leaf chain loop")
        visited.add(node)
        left, right, ents = _leaf_at(f, node)
        if left != prev:
            raise H5Error(f"leaf {node} left sibling {left} != previous {prev}")
        for size, mask, offs, child in ents:
            _check_entry(offs, size, child, f.full_size)
            key = (offs[0], offs[1])
            if last_key is not None and key <= last_key:
                raise H5Error(f"chunk keys not increasing at {offs}")
            last_key = key
            if offs[0] == TARGET_NAV_Y:
                found[offs[1]] = (child, size, mask)
            elif offs[0] > TARGET_NAV_Y:
                return _finish(f, found)
        if right == UNDEF:
            return _finish(f, found)
        prev, node = node, right


def target_chunks_by_scan(f: Prefix) -> dict[int, tuple[int, int, int]]:
    """Independent locator: collect target entries from every valid leaf in the prefix."""
    buf = f.buf
    found: dict[int, tuple[int, int, int]] = {}
    i = buf.find(b"TREE")
    while i >= 0:
        try:
            _l, _r, ents = _leaf_at(f, i)
            for size, mask, offs, child in ents:
                _check_entry(offs, size, child, f.full_size)
            for size, mask, offs, child in ents:
                if offs[0] == TARGET_NAV_Y:
                    if offs[1] in found and found[offs[1]] != (child, size, mask):
                        raise ValueError(f"conflicting entries for nav_x {offs[1]}")
                    found[offs[1]] = (child, size, mask)
        except (H5Error, PrefixShort):
            pass
        i = buf.find(b"TREE", i + 4)
    return _finish(f, found)


def _finish(f: Prefix, found: dict[int, tuple[int, int, int]]) -> dict[int, tuple[int, int, int]]:
    if tuple(sorted(found)) != TARGET_X_OFFSETS:
        missing = sorted(set(TARGET_X_OFFSETS) - set(found))
        raise PrefixShort(f"{len(missing)} target chunks not indexed yet (first {missing[:4]})")
    for x, (addr, size, _m) in found.items():
        f.read(addr, size)  # raises PrefixShort if the chunk is not inside the prefix
    return found


def decode_chunk(raw: bytes, mask: int, filters: list[int]) -> bytes:
    if mask >> len(filters):
        raise H5Error(f"filter mask {mask:#x} references undefined filters")
    data = raw
    for idx in range(len(filters) - 1, -1, -1):
        if mask & (1 << idx):
            continue
        if filters[idx] == FILTER_DEFLATE:
            dec = zlib.decompressobj()
            data = dec.decompress(data, CHUNK_BYTES + 1)
            if not dec.eof or dec.unused_data or dec.unconsumed_tail:
                raise H5Error("chunk deflate stream does not end exactly at its stored size")
        # shuffle with a 1-byte element is the identity permutation
    if len(data) != CHUNK_BYTES:
        raise H5Error(f"decoded chunk has {len(data)} bytes, expected {CHUNK_BYTES}")
    return data


def assemble_row(f: Prefix, chunks: dict[int, tuple[int, int, int]], filters: list[int]) -> bytes:
    """Return nav_y 32..33 x nav_x 0..254 x det_y x det_x as raw u8 (C order)."""
    rows = [bytearray() for _ in range(ROWS_KEPT)]
    for x in TARGET_X_OFFSETS:
        addr, size, mask = chunks[x]
        data = decode_chunk(f.read(addr, size), mask, filters)
        nx = min(CHUNK[1], NAV_X - x)
        for r in range(ROWS_KEPT):
            base = r * CHUNK[1] * FRAME
            rows[r] += data[base:base + nx * FRAME]
    out = b"".join(bytes(r) for r in rows)
    if len(out) != SAMPLE_BYTES:
        raise H5Error(f"assembled {len(out)} bytes, expected {SAMPLE_BYTES}")
    return out


def sha256_file(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for blk in iter(lambda: fh.read(1 << 20), b""):
            h.update(blk)
    return h.hexdigest()
