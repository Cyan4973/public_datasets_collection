#!/usr/bin/env python3
"""Synthetic self-test of the leaf-chain locator, chunk decode and row assembly.

Builds an in-memory "HDF5 prefix" with three chunk-index leaves (out of file
order, linked by sibling pointers), a decoy TREE signature inside chunk data,
64 target chunks of chunk-row nav_y=32 with known content (one of them stored
with the deflate filter skipped via the filter mask, the last one padded past
nav_x=254 with 0xFF planes that must be dropped), and checks that

* the build's chain walk and verify's signature scan find the same chunks,
* l4d.assemble_row and verify.independent_sample both reproduce the expected
  (2, 255, 257, 257) array byte for byte,
* truncating the prefix raises PrefixShort,
* a real zipfile member prefix inflates to the member's leading bytes and
  local-header mismatches are rejected.
"""
from __future__ import annotations

import io
import os
import struct
import sys
import zipfile
import zlib

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import l4d  # noqa: E402
import verify  # noqa: E402

F = l4d.FRAME
UNDEF = l4d.UNDEF


def frame_bytes(y: int, x: int) -> bytes:
    if x >= 255:
        return b"\xff" * F
    base = (y * 7 + x * 3) % 200
    row = bytes((base + i) % 253 if (i % 5 == 0) else 0 for i in range(257))
    fr = bytearray(row * 257)
    return bytes(fr)


def chunk_bytes(y0: int, x0: int) -> bytes:
    return b"".join(frame_bytes(y0 + dy, x0 + dx) for dy in range(2) for dx in range(4))


def leaf(entries: list[tuple[int, int, tuple[int, int], int]], left: int, right: int, end_key: tuple[int, int]) -> bytes:
    out = bytearray(b"TREE" + bytes([1, 0]) + struct.pack("<H", len(entries)) + struct.pack("<QQ", left, right))
    for size, mask, (y, x), child in entries:
        out += struct.pack("<II5Q", size, mask, y, x, 0, 0, 0) + struct.pack("<Q", child)
    out += struct.pack("<II5Q", 0, 0, end_key[0], end_key[1], 0, 0, 0)
    return bytes(out)


def main() -> None:
    buf = bytearray(b"\0" * 4096)
    # decoy signature that must be ignored (bad node type / level)
    buf[100:110] = b"TREE\x07\x03\x01\x00\x00\x00"
    chunk_pos = {}
    payload = {}
    for x in l4d.TARGET_X_OFFSETS:
        raw = chunk_bytes(32, x)
        mask = 0b10 if x == 64 else 0
        stored = raw if mask else zlib.compress(raw, 6)
        chunk_pos[x] = (len(buf), len(stored), mask)
        payload[x] = raw
        buf += stored
        if x == 128:
            buf += b"TREE" + b"\x01\x00\x99\x00" + b"\0" * 64  # decoy with 153 entries
    first_chunk = zlib.compress(chunk_bytes(0, 0))
    fc_addr = len(buf)
    buf += first_chunk
    leaf_size = 24 + 64 * 56 + 48
    l1, l3, l2 = len(buf), len(buf) + leaf_size, len(buf) + 2 * leaf_size
    e1 = [(len(first_chunk), 0, (0, 0), fc_addr)]
    e2 = [(chunk_pos[x][1], chunk_pos[x][2], (32, x), chunk_pos[x][0]) for x in l4d.TARGET_X_OFFSETS[:32]]
    e3 = [(chunk_pos[x][1], chunk_pos[x][2], (32, x), chunk_pos[x][0]) for x in l4d.TARGET_X_OFFSETS[32:]]
    e3.append((100, 0, (34, 0), 10))
    for blob in (leaf(e1, UNDEF, l2, (32, 0)), leaf(e3, l2, UNDEF, (34, 4)), leaf(e2, l1, l3, (32, 128))):
        buf += blob + b"\0" * (leaf_size - len(blob))
    full = len(buf) + 10_000_000
    f = l4d.Prefix(bytes(buf), full)
    a = l4d.target_chunks_by_chain(f)
    b = l4d.target_chunks_by_scan(f)
    assert a == b == chunk_pos, "chain/scan locator mismatch"
    expected = b"".join(frame_bytes(y, x) for y in (32, 33) for x in range(255))
    got = l4d.assemble_row(f, a, [2, 1])
    assert got == expected, "assemble_row mismatch"
    assert verify.independent_sample(f) == expected, "independent assembly mismatch"
    try:
        l4d.target_chunks_by_chain(l4d.Prefix(bytes(buf[: l2 + 100]), full))
        raise AssertionError("truncated prefix not detected")
    except l4d.PrefixShort:
        pass
    try:
        l4d.decode_chunk(zlib.compress(b"\0" * 100), 0, [2, 1])
        raise AssertionError("short chunk not rejected")
    except l4d.H5Error:
        pass

    member = os.urandom(50_000) + bytes(range(256)) * 4000
    zb = io.BytesIO()
    with zipfile.ZipFile(zb, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("dir/x_binned2.hdf5", member)
    zbytes = zb.getvalue()
    info = zipfile.ZipFile(io.BytesIO(zbytes)).getinfo("dir/x_binned2.hdf5")
    pre = zbytes[: info.header_offset + 30 + len(info.filename) + info.compress_size // 2]
    inflated = l4d.inflate_prefix(pre, info.filename, info.CRC, info.compress_size, info.file_size)
    assert 0 < len(inflated) < len(member) and member.startswith(inflated), "zip prefix inflate mismatch"
    try:
        l4d.inflate_prefix(pre, info.filename, info.CRC ^ 1, info.compress_size, info.file_size)
        raise AssertionError("CRC mismatch not rejected")
    except ValueError:
        pass
    print("selftest ok: chain==scan locator, assembly (with padded last chunk and mask-skipped deflate), "
          "truncation detection, zip prefix inflate")


if __name__ == "__main__":
    main()
