#!/usr/bin/env python3
"""Sparse (byte-range) HDF5 access for the European XFEL AGIPD-1M raw files of CXIDB ID 185.

Each RAW-R<run>-AGIPD<mm>-S<seq>.h5 file is about 23.4 GB, so the recipe never
holds a whole file.  It holds a handful of exact byte ranges of it (the header
region, the B-tree nodes on the path to the wanted chunks, the few small
cellId/trainId/pulseId chunks and the analog planes of the wanted frames).

``RangeView`` presents those ranges as one read-only byte sequence whose
length is the file's full Content-Length.  Any read that touches a byte that
was not fetched raises ``MissingRange``: nothing is ever guessed or zero-filled.

The view is handed to the unmodified repository HDF5 reader ``h5lite.py``
(copied verbatim from datasets/noaa_cdr_seaice_conc_nh_daily_u8/scripts/,
superblock v2, OHDR v2, fractal-heap links, v1 chunk B-tree).  ``h5lite`` uses
``struct.unpack_from`` on its buffer, which needs a real buffer object, so this
module swaps ``h5lite.struct`` for a shim that slices first and unpacks the
resulting ``bytes``.  Chunk addresses can be odd (first data chunk at byte
95,983), so every access is a plain byte slice, never an aligned word view.

``h5lite.H5File.chunk_index`` walks the entire chunk B-tree (about 50 leaf
nodes spread over the 23 GB file); ``find_chunk`` below descends only along the
path to one chunk, which is all the recipe fetches.
"""
from __future__ import annotations

import bisect
import struct as _struct
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import h5lite  # noqa: E402

H5Error = h5lite.H5Error

DET_PATH = ("INSTRUMENT", "SPB_DET_AGIPD1M-1", "DET", None, "image")
FRAME_BYTES = 2 * 512 * 128 * 2      # one (2, 512, 128) uint16 frame: analog + digital plane
ANALOG_BYTES = 512 * 128 * 2         # plane 0 only
CHUNK_FRAMES = 32


class _StructShim:
    calcsize = staticmethod(_struct.calcsize)
    unpack = staticmethod(_struct.unpack)
    pack = staticmethod(_struct.pack)
    error = _struct.error

    @staticmethod
    def unpack_from(fmt, buffer, offset=0):
        size = _struct.calcsize(fmt)
        return _struct.unpack(fmt, bytes(buffer[offset:offset + size]))


h5lite.struct = _StructShim


class MissingRange(H5Error):
    """A read touched bytes that are not among the fetched ranges."""


class RangeView:
    """Read-only sparse view: ``pieces`` maps absolute offset -> bytes."""

    def __init__(self, size: int, pieces: dict[int, bytes] | None = None, recorder: list | None = None):
        self.size = size
        self._starts: list[int] = []
        self._data: list[bytes] = []
        self.recorder = recorder
        for start, data in sorted((pieces or {}).items()):
            self.add(start, data)

    def add(self, start: int, data: bytes) -> None:
        if start < 0 or start + len(data) > self.size:
            raise H5Error(f"range {start}+{len(data)} exceeds file size {self.size}")
        i = bisect.bisect_left(self._starts, start)
        self._starts.insert(i, start)
        self._data.insert(i, bytes(data))

    def _fetch_missing(self, a: int, b: int) -> None:  # overridden by the discovery fetcher
        raise MissingRange(f"bytes {a}..{b - 1} were not fetched")

    def read(self, a: int, b: int) -> bytes:
        if a < 0 or b > self.size or a > b:
            raise H5Error(f"read {a}..{b} outside file of {self.size} bytes")
        if self.recorder is not None and b > a:
            self.recorder.append((a, b))
        out = bytearray()
        pos = a
        while pos < b:
            i = bisect.bisect_right(self._starts, pos) - 1
            if i >= 0 and pos < self._starts[i] + len(self._data[i]):
                piece = self._data[i]
                off = pos - self._starts[i]
                take = min(b - pos, len(piece) - off)
                out += piece[off:off + take]
                pos += take
                continue
            nxt = self._starts[i + 1] if i + 1 < len(self._starts) else b
            self._fetch_missing(pos, min(b, nxt) if nxt > pos else b)
        return bytes(out)

    def __len__(self) -> int:
        return self.size

    def __getitem__(self, key):
        if isinstance(key, int):
            if key < 0:
                key += self.size
            return self.read(key, key + 1)[0]
        start, stop, step = key.indices(self.size)
        if step != 1:
            raise H5Error("strided reads are not supported")
        return self.read(start, max(start, stop))


def find_chunk(f: h5lite.H5File, btree_addr: int, target: tuple[int, ...]) -> tuple[int, int, int]:
    """Descend a v1 raw-data chunk B-tree to the chunk whose key offsets equal ``target``.

    Returns (stored size, filter mask, chunk address).  Keys are compared
    lexicographically; child i of an internal node covers [key_i, key_{i+1}).
    """
    raw = f.raw
    rank = len(target)
    key_size = 8 + 8 * rank
    node = btree_addr
    expected_level = None
    while True:
        head = raw[node:node + 24]
        if head[:4] != b"TREE":
            raise H5Error(f"expected TREE at {node}")
        if head[4] != 1:
            raise H5Error("v1 B-tree is not a raw-data chunk index")
        level = head[5]
        if expected_level is not None and level != expected_level:
            raise H5Error("v1 B-tree level mismatch")
        used = int.from_bytes(head[6:8], "little")
        if used == 0:
            raise H5Error("empty v1 B-tree node")
        body = raw[node + 24:node + 24 + used * (key_size + 8) + key_size]
        keys = []
        children = []
        pos = 0
        for _ in range(used):
            size, mask = _struct.unpack_from("<II", body, pos)
            offsets = _struct.unpack_from(f"<{rank}Q", body, pos + 8)
            child = _struct.unpack_from("<Q", body, pos + key_size)[0]
            keys.append((size, mask, offsets))
            children.append(child)
            pos += key_size + 8
        final = _struct.unpack_from(f"<{rank}Q", body, pos + 8)
        offs = [k[2] for k in keys] + [final]
        if any(offs[i] >= offs[i + 1] for i in range(len(offs) - 1)):
            raise H5Error(f"v1 B-tree keys not strictly increasing at {node}")
        if not (offs[0] <= target < offs[-1] or (level == 0 and target in offs[:-1])):
            raise H5Error(f"chunk {target} outside node key range at {node}")
        i = bisect.bisect_right(offs[:-1], target) - 1
        if i < 0:
            raise H5Error(f"chunk {target} precedes node {node}")
        if level == 0:
            if offs[i] != target:
                raise H5Error(f"chunk {target} not present in leaf {node}")
            size, mask, _ = keys[i]
            return size, mask, children[i]
        node = children[i]
        expected_level = level - 1


def open_image(f: h5lite.H5File) -> tuple[int, str, dict[str, int]]:
    """Resolve /INSTRUMENT/SPB_DET_AGIPD1M-1/DET/<m>CH0:xtdf/image; return (module, channel name, links)."""
    node = f.links(f.root_addr)
    if "INSTRUMENT" not in node:
        raise H5Error("no /INSTRUMENT group")
    node = f.links(node["INSTRUMENT"])
    if list(node) != ["SPB_DET_AGIPD1M-1"]:
        raise H5Error(f"unexpected /INSTRUMENT members {list(node)}")
    node = f.links(node["SPB_DET_AGIPD1M-1"])
    node = f.links(node["DET"])
    if len(node) != 1:
        raise H5Error(f"expected one detector channel, found {list(node)}")
    channel = next(iter(node))
    if not channel.endswith("CH0:xtdf") or not channel[:-8].isdigit():
        raise H5Error(f"unexpected channel name {channel!r}")
    module = int(channel[:-8])
    node = f.links(node[channel])
    node = f.links(node["image"])
    return module, channel, node


UINT16_LE = bytes.fromhex("1000000002000000")
UINT64_LE = bytes.fromhex("1000000008000000")


def check_dataset(f: h5lite.H5File, addr: int, name: str) -> dict:
    """Validate the exact layout the recipe relies on; return the h5lite dataset info."""
    ds = f.dataset(addr)
    dtype = ds["datatype"][:8]
    if ds["filters"]:
        raise H5Error(f"{name}: unexpected filter pipeline {ds['filters']}")
    if ds["layout_class"] != 2:
        raise H5Error(f"{name}: not chunked")
    shape = ds["shape"]
    if name == "data":
        if dtype != UINT16_LE or len(shape) != 4 or shape[1:] != (2, 512, 128):
            raise H5Error(f"data: unexpected dtype {dtype.hex()} or shape {shape}")
        if tuple(ds["chunk_dims"]) != (CHUNK_FRAMES, 2, 512, 128, 2):
            raise H5Error(f"data: unexpected chunk dims {ds['chunk_dims']}")
    else:
        want = {"cellId": (UINT16_LE, 2), "trainId": (UINT64_LE, 8), "pulseId": (UINT64_LE, 8)}[name]
        if dtype != want[0] or len(shape) != 2 or shape[1] != 1:
            raise H5Error(f"{name}: unexpected dtype {dtype.hex()} or shape {shape}")
        if tuple(ds["chunk_dims"]) != (CHUNK_FRAMES, 1, want[1]):
            raise H5Error(f"{name}: unexpected chunk dims {ds['chunk_dims']}")
    return ds


def locate(view: RangeView, chunk_index: int) -> dict:
    """Resolve the image datasets and the chunk ``chunk_index`` of data/cellId/trainId/pulseId."""
    f = h5lite.H5File(view)
    module, channel, img = open_image(f)
    out = {"module": module, "channel": channel}
    data = check_dataset(f, img["data"], "data")
    n_frames = data["shape"][0]
    out["n_frames"] = n_frames
    if not 0 <= chunk_index * CHUNK_FRAMES < n_frames:
        raise H5Error(f"chunk {chunk_index} outside {n_frames} frames")
    first = chunk_index * CHUNK_FRAMES
    size, mask, addr = find_chunk(f, data["chunk_btree"], (first, 0, 0, 0, 0))
    if size != CHUNK_FRAMES * FRAME_BYTES or mask != 0:
        raise H5Error(f"data chunk {chunk_index}: size {size} mask {mask}")
    out["data_addr"] = addr
    for name, width, code in (("cellId", 2, "H"), ("trainId", 8, "Q"), ("pulseId", 8, "Q")):
        ds = check_dataset(f, img[name], name)
        if ds["shape"][0] != n_frames:
            raise H5Error(f"{name} length {ds['shape'][0]} != data length {n_frames}")
        size, mask, caddr = find_chunk(f, ds["chunk_btree"], (first, 0, 0))
        if size != CHUNK_FRAMES * width or mask != 0:
            raise H5Error(f"{name} chunk {chunk_index}: size {size} mask {mask}")
        out[name] = list(_struct.unpack(f"<{CHUNK_FRAMES}{code}", view[caddr:caddr + size]))
        out[name + "_addr"] = caddr
    return out


def analog_offset(data_addr: int, k: int) -> int:
    """Absolute file offset of plane 0 (analog) of frame k inside a data chunk."""
    if not 0 <= k < CHUNK_FRAMES:
        raise H5Error(f"frame {k} outside chunk")
    return data_addr + k * FRAME_BYTES
