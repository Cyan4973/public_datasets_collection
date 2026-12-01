#!/usr/bin/env python3
"""Minimal pure-standard-library reader for the Open-H-RF zea HDF5 files.

Adapted from datasets/hf_openhrf_ulmshare_mouse_brain_iq_i16/scripts/zea_h5.py
(same HDF5 subset); the blosc decoder is generalised from typesize 2 to any
typesize (the NuevoSono IVUS raw_data is float32, typesize 4) and can stop
after the blocks that cover a requested prefix of the chunk.

Scope is exactly what these files use, and anything else raises ``H5Error``:

* superblock version 2 (8-byte offsets/lengths, lookup3 checksum verified),
  root object header at the address the superblock names
* version-1 object headers with continuation messages (0x10)
* old-style groups: Symbol Table message (0x11) -> group B-tree v1
  (``TREE`` node type 0) -> ``SNOD`` symbol nodes, names in a local ``HEAP``
* Dataspace (0x01, v1/v2), Datatype (0x03), Filter Pipeline (0x0B, v1),
  Data Layout v3 (0x08: compact, contiguous, chunked)
* scalar variable-length strings in a global heap collection (``GCOL``)
* raw-data chunk index in a version-1 B-tree (``TREE`` node type 1), searched
  top-down for one chunk coordinate
* the Blosc filter (HDF5 filter id 32001) as configured in these files:
  blosc1 frames with flags 0x94 (bit-shuffle, no block split, zstd codec);
  each block is a 4-byte compressed length plus one zstd frame (or the raw
  bit-shuffled block when the compressed length equals the block length),
  decompressed with the ``zstd`` CLI and bit-unshuffled in pure Python.

``raw`` is any object with ``read(addr, length) -> bytes``.  ``BlockStore``
serves reads from locally cached aligned blocks of a remote file and raises
``MissingBlock`` for a block that is not cached yet, so ``download.sh`` can
fetch it with curl and retry; this module never touches the network.
"""
from __future__ import annotations

import os
import struct
import subprocess
from pathlib import Path

UNDEF = 0xFFFFFFFFFFFFFFFF
HDF5_SIGNATURE = b"\x89HDF\r\n\x1a\n"
BLOSC_FILTER_ID = 32001
BLOSC_FLAGS = 0x94           # bit-shuffle (0x04) | no block split (0x10) | zstd codec (4 << 5)
_M32 = 0xFFFFFFFF


class H5Error(ValueError):
    """Malformed or out-of-scope structure."""


class MissingBlock(Exception):
    def __init__(self, index: int) -> None:
        super().__init__(f"missing block {index}")
        self.index = index


class BlockStore:
    """Sparse read-only view of a remote file: block i = bytes [i*bs, (i+1)*bs)."""

    def __init__(self, directory: Path, size: int, block_size: int) -> None:
        self.directory = Path(directory)
        self.size = size
        self.block_size = block_size
        self._cache: dict[int, bytes] = {}

    def block_path(self, index: int) -> Path:
        return self.directory / f"blk_{index:08d}.bin"

    def block_span(self, index: int) -> tuple[int, int]:
        start = index * self.block_size
        return start, min(self.size, start + self.block_size) - 1

    def block(self, index: int) -> bytes:
        if index in self._cache:
            return self._cache[index]
        path = self.block_path(index)
        if not path.is_file():
            raise MissingBlock(index)
        data = path.read_bytes()
        start, end = self.block_span(index)
        if len(data) != end - start + 1:
            raise H5Error(f"{path}: {len(data)} bytes, expected {end - start + 1}")
        self._cache[index] = data
        return data

    def read(self, addr: int, length: int) -> bytes:
        if addr < 0 or length < 0 or addr + length > self.size:
            raise H5Error(f"read [{addr}, +{length}) outside file of {self.size} bytes")
        out = bytearray()
        while length > 0:
            index, offset = divmod(addr, self.block_size)
            piece = self.block(index)[offset:offset + length]
            out += piece
            addr += len(piece)
            length -= len(piece)
        return bytes(out)


class BytesReader:
    def __init__(self, data: bytes) -> None:
        self.data = data
        self.size = len(data)

    def read(self, addr: int, length: int) -> bytes:
        if addr < 0 or addr + length > self.size:
            raise H5Error(f"read [{addr}, +{length}) outside buffer of {self.size} bytes")
        return self.data[addr:addr + length]


def _u(buf: bytes, pos: int, size: int) -> int:
    if pos + size > len(buf):
        raise H5Error("truncated structure")
    return int.from_bytes(buf[pos:pos + size], "little")


def _rot(x: int, k: int) -> int:
    return ((x << k) | (x >> (32 - k))) & _M32


def lookup3(data: bytes, initval: int = 0) -> int:
    """Jenkins lookup3 hashlittle, the checksum HDF5 uses for v2 metadata."""
    length = len(data)
    a = b = c = (0xDEADBEEF + length + initval) & _M32
    pos = 0
    while length > 12:
        a = (a + int.from_bytes(data[pos:pos + 4], "little")) & _M32
        b = (b + int.from_bytes(data[pos + 4:pos + 8], "little")) & _M32
        c = (c + int.from_bytes(data[pos + 8:pos + 12], "little")) & _M32
        a = (a - c) & _M32; a ^= _rot(c, 4); c = (c + b) & _M32
        b = (b - a) & _M32; b ^= _rot(a, 6); a = (a + c) & _M32
        c = (c - b) & _M32; c ^= _rot(b, 8); b = (b + a) & _M32
        a = (a - c) & _M32; a ^= _rot(c, 16); c = (c + b) & _M32
        b = (b - a) & _M32; b ^= _rot(a, 19); a = (a + c) & _M32
        c = (c - b) & _M32; c ^= _rot(b, 4); b = (b + a) & _M32
        pos += 12
        length -= 12
    if length == 0:
        return c
    tail = data[pos:] + b"\0" * (12 - length)
    a = (a + int.from_bytes(tail[0:4], "little")) & _M32
    b = (b + int.from_bytes(tail[4:8], "little")) & _M32
    c = (c + int.from_bytes(tail[8:12], "little")) & _M32
    c ^= b; c = (c - _rot(b, 14)) & _M32
    a ^= c; a = (a - _rot(c, 11)) & _M32
    b ^= a; b = (b - _rot(a, 25)) & _M32
    c ^= b; c = (c - _rot(b, 16)) & _M32
    a ^= c; a = (a - _rot(c, 4)) & _M32
    b ^= a; b = (b - _rot(a, 14)) & _M32
    c ^= b; c = (c - _rot(b, 24)) & _M32
    return c


class ZeaFile:
    def __init__(self, raw) -> None:
        self.raw = raw
        sb = raw.read(0, 48)
        if sb[:8] != HDF5_SIGNATURE:
            raise H5Error("not an HDF5 file")
        if sb[8] != 2 or sb[9] != 8 or sb[10] != 8:
            raise H5Error(f"superblock version {sb[8]} / offset size {sb[9]} out of scope")
        if lookup3(sb[:44]) != _u(sb, 44, 4):
            raise H5Error("superblock checksum mismatch")
        if _u(sb, 12, 8) != 0:
            raise H5Error("non-zero base address")
        self.eof = _u(sb, 28, 8)
        if self.eof != raw.size:
            raise H5Error(f"superblock EOF {self.eof} != file size {raw.size}")
        self.root = _u(sb, 36, 8)

    # ------------------------------------------------------------ objects
    def messages(self, addr: int) -> list[tuple[int, bytes]]:
        head = self.raw.read(addr, 16)
        if head[0] != 1:
            raise H5Error(f"object header at {addr}: version {head[0]} out of scope")
        count = _u(head, 2, 2)
        blocks = [(addr + 16, _u(head, 8, 4))]
        out: list[tuple[int, bytes]] = []
        seen = 0
        while blocks:
            start, length = blocks.pop(0)
            body = self.raw.read(start, length)
            pos = 0
            while pos + 8 <= length:
                mtype, msize = _u(body, pos, 2), _u(body, pos + 2, 2)
                data = body[pos + 8:pos + 8 + msize]
                if len(data) != msize:
                    raise H5Error(f"object header at {addr}: truncated message")
                seen += 1
                if mtype == 0x10:
                    blocks.append((_u(data, 0, 8), _u(data, 8, 8)))
                elif mtype != 0:
                    out.append((mtype, data))
                pos += 8 + msize
        if seen != count:
            raise H5Error(f"object header at {addr}: {seen} messages, header says {count}")
        return out

    def local_heap(self, addr: int) -> bytes:
        head = self.raw.read(addr, 32)
        if head[:4] != b"HEAP":
            raise H5Error(f"no local heap at {addr}")
        return self.raw.read(_u(head, 24, 8), _u(head, 8, 8))

    def group(self, addr: int) -> dict[str, int]:
        tables = [data for mtype, data in self.messages(addr) if mtype == 0x11]
        if len(tables) != 1:
            raise H5Error(f"object at {addr} is not an old-style group")
        btree, heap_addr = _u(tables[0], 0, 8), _u(tables[0], 8, 8)
        heap = self.local_heap(heap_addr)
        links: dict[str, int] = {}

        def name_at(offset: int) -> str:
            end = heap.find(b"\0", offset)
            if end < 0:
                raise H5Error("unterminated link name")
            return heap[offset:end].decode("utf-8")

        def visit(node: int) -> None:
            head = self.raw.read(node, 24)
            if head[:4] != b"TREE" or head[4] != 0:
                raise H5Error(f"group B-tree node at {node} invalid")
            level, entries = head[5], _u(head, 6, 2)
            body = self.raw.read(node + 24, entries * 16 + 8)
            for i in range(entries):
                child = _u(body, 8 + i * 16, 8)
                if level > 0:
                    visit(child)
                    continue
                snod = self.raw.read(child, 8)
                if snod[:4] != b"SNOD":
                    raise H5Error(f"symbol node at {child} invalid")
                symbols = _u(snod, 6, 2)
                table = self.raw.read(child + 8, symbols * 40)
                for j in range(symbols):
                    links[name_at(_u(table, j * 40, 8))] = _u(table, j * 40 + 8, 8)

        visit(btree)
        return links

    def resolve(self, path: str) -> int:
        addr = self.root
        for part in path.strip("/").split("/"):
            links = self.group(addr)
            if part not in links:
                raise H5Error(f"{path}: no member {part!r}")
            addr = links[part]
        return addr

    # ------------------------------------------------------------ datasets
    def dataset(self, path: str) -> dict:
        info: dict = {"path": path}
        for mtype, data in self.messages(self.resolve(path)):
            if mtype == 0x01:
                version, rank = data[0], data[1]
                pos = 8 if version == 1 else 4
                if version not in (1, 2):
                    raise H5Error(f"{path}: dataspace version {version}")
                info["shape"] = tuple(_u(data, pos + 8 * i, 8) for i in range(rank))
            elif mtype == 0x03:
                info["dtype_class"] = data[0] & 0x0F
                info["dtype_flags"] = data[1] | (data[2] << 8) | (data[3] << 16)
                info["dtype_size"] = _u(data, 4, 4)
                info["dtype_raw"] = data
            elif mtype == 0x0B:
                info["filters"] = decode_filters(data)
            elif mtype == 0x08:
                if data[0] != 3:
                    raise H5Error(f"{path}: layout version {data[0]}")
                layout = data[1]
                info["layout"] = layout
                if layout == 0:
                    size = _u(data, 2, 2)
                    info["data"] = data[4:4 + size]
                elif layout == 1:
                    info["data_addr"], info["data_size"] = _u(data, 2, 8), _u(data, 10, 8)
                elif layout == 2:
                    dims = data[2]
                    info["btree"] = _u(data, 3, 8)
                    info["chunk"] = tuple(_u(data, 11 + 4 * i, 4) for i in range(dims))
                else:
                    raise H5Error(f"{path}: layout class {layout}")
        return info

    def contiguous_bytes(self, info: dict) -> bytes:
        if info.get("layout") == 0:
            return info["data"]
        if info.get("layout") == 1:
            if info["data_size"] > 1 << 20:
                raise H5Error(f"{info['path']}: contiguous payload too large for a metadata read")
            return self.raw.read(info["data_addr"], info["data_size"])
        raise H5Error(f"{info['path']}: not a compact/contiguous dataset")

    def global_heap_object(self, addr: int, index: int) -> bytes:
        head = self.raw.read(addr, 16)
        if head[:4] != b"GCOL":
            raise H5Error(f"no global heap collection at {addr}")
        size = _u(head, 8, 8)
        body = self.raw.read(addr, size)
        pos = 16
        while pos + 16 <= size:
            obj, length = _u(body, pos, 2), _u(body, pos + 8, 8)
            if obj == 0:
                break
            if obj == index:
                return body[pos + 16:pos + 16 + length]
            pos += 16 + (length + 7) // 8 * 8
        raise H5Error(f"global heap {addr}: object {index} not found")

    def scalar_string(self, path: str) -> str:
        info = self.dataset(path)
        if info.get("shape") != ():
            raise H5Error(f"{path}: not scalar")
        payload = self.contiguous_bytes(info)
        if info["dtype_class"] == 9:      # variable-length string: len, heap addr, index
            length = _u(payload, 0, 4)
            value = self.global_heap_object(_u(payload, 4, 8), _u(payload, 12, 4))
            if len(value) < length:
                raise H5Error(f"{path}: short vlen string")
            return value[:length].decode("utf-8")
        if info["dtype_class"] == 3:      # fixed-length string
            return payload.split(b"\0", 1)[0].decode("utf-8")
        raise H5Error(f"{path}: datatype class {info['dtype_class']} is not a string")

    def scalar_f32(self, path: str) -> float:
        info = self.dataset(path)
        if info.get("shape") != () or info["dtype_class"] != 1 or info["dtype_size"] != 4:
            raise H5Error(f"{path}: not a scalar float32")
        return struct.unpack("<f", self.contiguous_bytes(info))[0]

    def find_chunk(self, info: dict, coord: tuple[int, ...]) -> tuple[int, int, int]:
        """(address, stored size, filter mask) of the chunk starting at coord."""
        rank = len(info["shape"])
        if len(coord) != rank:
            raise H5Error("coordinate rank mismatch")
        key_size = 8 + 8 * (rank + 1)
        node = info["btree"]
        expected_level = None
        while True:
            head = self.raw.read(node, 24)
            if head[:4] != b"TREE" or head[4] != 1:
                raise H5Error(f"chunk B-tree node at {node} invalid")
            level, entries = head[5], _u(head, 6, 2)
            if expected_level is not None and level != expected_level:
                raise H5Error(f"chunk B-tree node at {node}: level {level}, expected {expected_level}")
            body = self.raw.read(node + 24, (entries + 1) * key_size + entries * 8)
            keys, children = [], []
            for i in range(entries + 1):
                pos = i * (key_size + 8)
                keys.append((_u(body, pos, 4), _u(body, pos + 4, 4),
                             tuple(_u(body, pos + 8 + 8 * j, 8) for j in range(rank))))
                if i < entries:
                    children.append(_u(body, pos + key_size, 8))
            chosen = None
            for i in range(entries):
                upper = keys[i + 1][2]
                if keys[i][2] <= coord and (coord < upper or (i == entries - 1 and level > 0)):
                    chosen = i
                    break
            if chosen is None:
                raise H5Error(f"chunk {coord} not covered by node at {node}")
            if level == 0:
                size, mask, start = keys[chosen]
                if start != coord:
                    raise H5Error(f"chunk {coord} absent (leaf holds {start})")
                return children[chosen], size, mask
            node = children[chosen]
            expected_level = level - 1


def decode_filters(data: bytes) -> list[tuple[int, int, tuple[int, ...]]]:
    if data[0] != 1:
        raise H5Error(f"filter pipeline version {data[0]} out of scope")
    count = data[1]
    pos = 8
    out = []
    for _ in range(count):
        fid, name_len, flags, nvals = _u(data, pos, 2), _u(data, pos + 2, 2), _u(data, pos + 4, 2), _u(data, pos + 6, 2)
        pos += 8 + name_len
        values = tuple(_u(data, pos + 4 * i, 4) for i in range(nvals))
        pos += 4 * nvals + (4 if nvals % 2 else 0)
        out.append((fid, flags, values))
    return out


# ---------------------------------------------------------------- blosc
_SPREAD = [bytes((x >> k) & 1 for k in range(8)) for x in range(256)]


def bitunshuffle(buf: bytes, typesize: int) -> bytes:
    """Inverse of bitshuffle's bshuf_trans_bit_elem for len(buf)/typesize % 8 == 0.

    Stored layout: typesize*8 bit planes of n/8 bytes each, plane B*8+b holding
    bit b of byte B of every element, element 8i+k at bit k of plane byte i.
    """
    n, rem = divmod(len(buf), typesize)
    if rem or n % 8:
        raise H5Error("bitshuffle block is not a whole number of 8-element groups")
    plane = n // 8
    out = bytearray(len(buf))
    for byte_pos in range(typesize):
        acc = 0
        for bit in range(8):
            start = (byte_pos * 8 + bit) * plane
            spread = b"".join(map(_SPREAD.__getitem__, buf[start:start + plane]))
            acc |= int.from_bytes(spread, "little") << bit
        out[byte_pos::typesize] = acc.to_bytes(n, "little")
    return bytes(out)


def bitshuffle(buf: bytes, typesize: int) -> bytes:
    """Forward transform (reference implementation used by the self-test only)."""
    n = len(buf) // typesize
    plane = n // 8
    out = bytearray(len(buf))
    for byte_pos in range(typesize):
        for bit in range(8):
            base = (byte_pos * 8 + bit) * plane
            for i in range(plane):
                value = 0
                for k in range(8):
                    value |= ((buf[(8 * i + k) * typesize + byte_pos] >> bit) & 1) << k
                out[base + i] = value
    return bytes(out)


def blosc_header(frame: bytes) -> dict:
    if len(frame) < 16:
        raise H5Error("blosc frame shorter than its header")
    return {"version": frame[0], "versionlz": frame[1], "flags": frame[2], "typesize": frame[3],
            "nbytes": _u(frame, 4, 4), "blocksize": _u(frame, 8, 4), "cbytes": _u(frame, 12, 4)}


def zstd_decompress(data: bytes) -> bytes:
    result = subprocess.run(["zstd", "-d", "-c", "-q"], input=data, capture_output=True)
    if result.returncode != 0:
        raise H5Error(f"zstd failed: {result.stderr.decode(errors='replace')[:200]}")
    return result.stdout


def blosc_block_bytes(frame: bytes, block: int) -> bytes:
    """Bit-shuffled bytes of one blosc block (zstd-decompressed or stored raw)."""
    h = blosc_header(frame)
    nbytes, blocksize = h["nbytes"], h["blocksize"]
    block_len = min(blocksize, nbytes - block * blocksize)
    start = _u(frame, 16 + 4 * block, 4)
    csize = _u(frame, start, 4)
    payload = frame[start + 4:start + 4 + csize]
    if len(payload) != csize:
        raise H5Error(f"blosc block {block} truncated")
    raw = payload if csize == block_len else zstd_decompress(payload)
    if len(raw) != block_len:
        raise H5Error(f"blosc block {block}: {len(raw)} bytes, expected {block_len}")
    return raw


def blosc_decode(frame: bytes, expected_nbytes: int, typesize: int, prefix: int | None = None) -> bytes:
    """Decode one blosc1 frame as written by these files (flags 0x94).

    With ``prefix`` only the blocks covering the first ``prefix`` decoded
    bytes are decompressed and the result is cut to exactly ``prefix`` bytes
    (used for the edge chunk of a frame whose n_tx is not a multiple of the
    chunk height: the rows past n_tx are HDF5 chunk padding).
    """
    h = blosc_header(frame)
    if h["version"] != 2 or h["flags"] != BLOSC_FLAGS or h["typesize"] != typesize:
        raise H5Error(f"unexpected blosc header {h} (want flags 0x94, typesize {typesize})")
    if h["cbytes"] != len(frame) or h["nbytes"] != expected_nbytes:
        raise H5Error(f"blosc sizes {h} do not match frame {len(frame)} / expected {expected_nbytes}")
    nbytes, blocksize = h["nbytes"], h["blocksize"]
    if blocksize <= 0 or blocksize % (8 * typesize):
        raise H5Error(f"blosc blocksize {blocksize} is not a multiple of 8 elements")
    if nbytes % (8 * typesize):
        raise H5Error(f"blosc nbytes {nbytes} is not a multiple of 8 elements")
    want = nbytes if prefix is None else prefix
    if not 0 < want <= nbytes:
        raise H5Error(f"prefix {prefix} outside (0, {nbytes}]")
    nblocks = (want + blocksize - 1) // blocksize
    out = bytearray()
    for i in range(nblocks):
        out += bitunshuffle(blosc_block_bytes(frame, i), typesize)
    return bytes(out[:want])


def env_data_root(repo_root: Path) -> Path:
    data_dir = os.environ.get("DATA_DIR", ".data")
    path = Path(data_dir)
    return path if path.is_absolute() else repo_root / path
