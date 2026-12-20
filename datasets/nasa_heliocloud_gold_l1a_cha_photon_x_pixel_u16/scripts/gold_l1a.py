#!/usr/bin/env python3
"""Read the variables this recipe needs from a GOLD L1A photon-list netCDF4 file.

Builds on scripts/h5lite.py (structure walker: superblock, v2 object headers,
dense links/attributes, v1 chunk B-trees). This module adds what h5lite does
not do: assembling 1-D chunked datasets through the HDF5 filter pipeline
(shuffle id 2, deflate id 1; the order written in the pipeline message is
applied in reverse on read), contiguous scalars, and the GOLD-specific
checks. Variables are looked up by their netCDF name, never by position.
"""
from __future__ import annotations

import struct
import zlib

import h5lite

FILTER_DEFLATE = 1
FILTER_SHUFFLE = 2


def unshuffle(data: bytes, elem: int) -> bytes:
    """Inverse of the HDF5 byte-shuffle filter for ``elem``-byte elements.

    HDF5 stores byte lane k of every element contiguously (lane-major); bytes
    that do not form a whole element are left untouched at the end.
    """
    if elem <= 1:
        return bytes(data)
    n = len(data) // elem
    out = bytearray(len(data))
    for lane in range(elem):
        out[lane:n * elem:elem] = data[lane * n:(lane + 1) * n]
    out[n * elem:] = data[n * elem:]
    return bytes(out)


def datatype_info(dt: bytes) -> tuple[str, int]:
    """(struct code, element size) for little-endian fixed-point / float datatypes."""
    klass = dt[0] & 0x0F
    bits0 = dt[1]
    size = struct.unpack_from("<I", dt, 4)[0]
    if klass == 0:
        if bits0 & 0x01:
            raise h5lite.H5Error("big-endian integer dataset")
        code = {1: "B", 2: "H", 4: "I", 8: "Q"}[size]
        return (code.lower() if bits0 & 0x08 else code), size
    if klass == 1:
        if bits0 & 0x01:
            raise h5lite.H5Error("big-endian float dataset")
        return {4: "f", 8: "d"}[size], size
    raise h5lite.H5Error(f"unsupported datatype class {klass}")


class GoldFile:
    def __init__(self, raw: bytes):
        self.h5 = h5lite.H5File(raw)
        self.links = self.h5.links(self.h5.root_addr)

    def attrs(self, name: str | None = None) -> dict:
        return self.h5.attributes(self.h5.root_addr if name is None else self.links[name])

    def info(self, name: str) -> dict:
        if name not in self.links:
            raise h5lite.H5Error(f"variable {name!r} not found")
        return self.h5.dataset(self.links[name])

    def raw_bytes(self, name: str) -> tuple[bytes, str, int, tuple[int, ...]]:
        """Decoded little-endian payload bytes of a 0-D or 1-D dataset."""
        d = self.info(name)
        code, elem = datatype_info(d["datatype"])
        shape = d["shape"]
        if len(shape) > 1:
            raise h5lite.H5Error(f"{name}: rank {len(shape)} is out of scope")
        total = shape[0] if shape else 1
        raw = self.h5.raw
        if d["layout_class"] == 1:  # contiguous
            lay = d["layout_raw"]
            addr, size = struct.unpack_from("<QQ", lay, 2)
            if size != total * elem or addr + size > len(raw):
                raise h5lite.H5Error(f"{name}: contiguous extent mismatch")
            return raw[addr:addr + size], code, elem, shape
        if d["layout_class"] != 2:
            raise h5lite.H5Error(f"{name}: layout class {d['layout_class']} is out of scope")
        cdims = d["chunk_dims"]
        if len(cdims) != 2 or cdims[1] != elem:
            raise h5lite.H5Error(f"{name}: unexpected chunk dims {cdims}")
        clen = cdims[0]
        if total == 0:
            if d["chunk_btree"] != h5lite.UNDEF:
                raise h5lite.H5Error(f"{name}: empty dataset with a chunk index")
            return b"", code, elem, shape
        filters = d["filters"]
        for fid, _flags, client in filters:
            if fid not in (FILTER_DEFLATE, FILTER_SHUFFLE):
                raise h5lite.H5Error(f"{name}: filter {fid} is out of scope")
            if fid == FILTER_SHUFFLE and client and client[0] != elem:
                raise h5lite.H5Error(f"{name}: shuffle element size {client[0]} != {elem}")
        entries, _final = self.h5.chunk_index(d["chunk_btree"], 2)
        entries.sort(key=lambda e: e[2])
        n_chunks = -(-total // clen)
        if [e[2] for e in entries] != [(i * clen, 0) for i in range(n_chunks)]:
            raise h5lite.H5Error(f"{name}: chunk offsets are not the dense 0..{n_chunks - 1} lattice")
        out = bytearray()
        for stored, mask, _offs, addr in entries:
            if addr + stored > len(raw):
                raise h5lite.H5Error(f"{name}: chunk beyond end of file")
            buf = raw[addr:addr + stored]
            for pos in range(len(filters) - 1, -1, -1):
                if mask & (1 << pos):
                    continue
                fid = filters[pos][0]
                if fid == FILTER_DEFLATE:
                    dec = zlib.decompressobj()
                    buf = dec.decompress(buf)
                    if not dec.eof or dec.unused_data:
                        raise h5lite.H5Error(f"{name}: truncated or padded deflate stream")
                else:
                    buf = unshuffle(buf, elem)
            if len(buf) != clen * elem:
                raise h5lite.H5Error(f"{name}: decoded chunk has {len(buf)} bytes, expected {clen * elem}")
            out += buf
        return bytes(out[:total * elem]), code, elem, shape

    def values(self, name: str) -> tuple:
        data, code, elem, _shape = self.raw_bytes(name)
        return struct.unpack(f"<{len(data) // elem}{code}", data)


def mode_check(gf: GoldFile) -> tuple[bool, str]:
    """Dayside disk-scan regime test applied by build.py and (independently) verify.py."""
    chan = gf.values("Channel_ID")
    if chan != (0,):
        return False, f"Channel_ID={chan}"
    obs_type = set(gf.values("Obs_Type"))
    slit = set(gf.values("Slit_Position"))
    if obs_type != {1}:
        return False, f"Obs_Type={sorted(obs_type)}"
    if slit != {6}:
        return False, f"Slit_Position={sorted(slit)}"
    return True, "ok"
