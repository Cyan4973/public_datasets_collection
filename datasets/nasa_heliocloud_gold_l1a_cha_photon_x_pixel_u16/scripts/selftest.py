#!/usr/bin/env python3
"""Self-test of the build decoder (gold_l1a) and the independent verify decoder.

Builds a synthetic in-memory HDF5 fragment: a checksummed v2 object header
(dataspace, uint16 datatype, v3 chunked layout, shuffle+deflate filter
pipeline) and a v1 chunk B-tree whose three chunks hold a 17-element uint16
array in 7-element chunks (the last one padded, as HDF5 writes it). One chunk
carries filter-mask bit 1 (deflate skipped). Both decoders must return the
original values; tampering (a missing chunk, a truncated deflate stream) must
be rejected. Also checks both unshuffle implementations against a forward
shuffle, including a ragged tail.
"""
from __future__ import annotations

import os
import random
import struct
import sys
import zlib

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import gold_l1a  # noqa: E402
import h5lite  # noqa: E402
import verify  # noqa: E402


def shuffle(data: bytes, elem: int) -> bytes:
    n = len(data) // elem
    return b"".join(bytes(data[i * elem + k] for i in range(n)) for k in range(elem)) + data[n * elem:]


def ohdr(messages: list[tuple[int, bytes]]) -> bytes:
    body = b"".join(struct.pack("<BHB", t, len(p), 0) + p for t, p in messages)
    head = b"OHDR" + bytes([2, 0x01]) + struct.pack("<H", len(body))
    block = head + body
    return block + struct.pack("<I", h5lite.lookup3(block))


def synth(values: list[int], clen: int, skip_deflate_on: int | None = None, drop_chunk: int | None = None,
          truncate_chunk: int | None = None) -> tuple[bytes, int]:
    total = len(values)
    nchunks = -(-total // clen)
    padded = values + [0] * (nchunks * clen - total)
    raw = bytearray(b"\0" * 64)
    entries = []
    for c in range(nchunks):
        plain = struct.pack(f"<{clen}H", *padded[c * clen:(c + 1) * clen])
        stored = shuffle(plain, 2)
        mask = 0
        if c == skip_deflate_on:
            mask = 0b10
        else:
            stored = zlib.compress(stored, 6)
        if c == truncate_chunk:
            stored = stored[:-3]
        addr = len(raw)
        raw += stored
        if c != drop_chunk:
            entries.append((len(stored), mask, (c * clen, 0), addr))
    tree = len(raw)
    node = bytearray(b"TREE" + bytes([1, 0]) + struct.pack("<H", len(entries)) + struct.pack("<QQ", h5lite.UNDEF, h5lite.UNDEF))
    for size, mask, offs, addr in entries:
        node += struct.pack("<II2Q", size, mask, *offs) + struct.pack("<Q", addr)
    node += struct.pack("<II2Q", 0, 0, nchunks * clen, 0)
    raw += node
    dataspace = bytes([2, 1, 0, 1]) + struct.pack("<Q", total)
    datatype = bytes([0x10, 0, 0, 0]) + struct.pack("<I", 2) + struct.pack("<HH", 0, 16)
    layout = bytes([3, 2, 2]) + struct.pack("<Q", tree) + struct.pack("<II", clen, 2)
    filters = bytes([2, 2]) + struct.pack("<HHHI", 2, 0, 1, 2) + struct.pack("<HHHI", 1, 0, 1, 6)
    hdr = len(raw)
    raw += ohdr([(0x01, dataspace), (0x03, datatype), (0x08, layout), (0x0B, filters)])
    return bytes(raw), hdr


def h5_over(raw: bytes) -> h5lite.H5File:
    f = object.__new__(h5lite.H5File)
    f.raw = raw
    f.checked_blocks = 0
    return f


def build_decode(raw: bytes, hdr: int) -> list[int]:
    gf = object.__new__(gold_l1a.GoldFile)
    gf.h5 = h5_over(raw)
    gf.links = {"Event_X": hdr}
    return list(gf.values("Event_X"))


def verify_decode(raw: bytes, hdr: int) -> list[int]:
    data, size, _signed = verify.Var(h5_over(raw), hdr).data()
    return list(struct.unpack(f"<{len(data) // size}H", data))


def expect_failure(fn, *args) -> None:
    try:
        fn(*args)
    except (h5lite.H5Error, SystemExit, zlib.error, KeyError, struct.error):
        return
    raise AssertionError(f"{fn.__name__} accepted a corrupted synthetic file")


def main() -> int:
    rng = random.Random(20261220)
    for elem in (1, 2, 4, 8):
        for n in (0, 1, 15, 64):
            data = bytes(rng.randrange(256) for _ in range(n * elem + rng.randrange(elem)))
            sh = shuffle(data, elem)
            assert gold_l1a.unshuffle(sh, elem) == data, ("build unshuffle", elem, n)
            assert verify.unshuffle_arith(sh, elem) == data, ("verify unshuffle", elem, n)
    values = [0, 1, 4095, 1318, 1319, 2142, 0, 0, 65534, 3141, 7, 4094, 2, 1024, 513, 0, 4095]
    for skip in (None, 1):
        raw, hdr = synth(values, 7, skip_deflate_on=skip)
        assert build_decode(raw, hdr) == values, "build decoder mismatch"
        assert verify_decode(raw, hdr) == values, "verify decoder mismatch"
    big = [rng.randrange(4096) for _ in range(15358 * 2 + 77)]
    raw, hdr = synth(big, 15358)
    assert build_decode(raw, hdr) == big and verify_decode(raw, hdr) == big, "large synthetic mismatch"
    raw, hdr = synth(values, 7, drop_chunk=1)
    expect_failure(build_decode, raw, hdr)
    expect_failure(verify_decode, raw, hdr)
    raw, hdr = synth(values, 7, truncate_chunk=2)
    expect_failure(build_decode, raw, hdr)
    expect_failure(verify_decode, raw, hdr)
    print("selftest_ok unshuffle(1,2,4,8-byte, ragged tails) chunked shuffle+deflate decode (build+verify), "
          "filter-mask skip, missing-chunk and truncated-deflate rejection")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
