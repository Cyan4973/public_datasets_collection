#!/usr/bin/env python3
"""Synthetic self-test for h5v1.py and the atms_sdr.py value policy.

Writes a tiny HDF5 file in memory with the same structural subset as IDPS ATMS
SDR granules (1024-byte user block, superblock v0 with base address = user
block size, v1 object headers with a continuation block, nested symbol-table
groups, single-chunk datasets with shuffle(element size)+deflate(5) indexed by
a v1 chunk B-tree): a uint16 BrightnessTemperature cube and a float32
BrightnessTemperatureFactors pair. Checks both decode paths return the exact
bytes, and that wrong filter order, truncated deflate stream, wrong shape,
big-endian datatype, signed datatype and changed factors are rejected.
"""
from __future__ import annotations

import random
import struct
import sys
import zlib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import h5v1  # noqa: E402
import atms_sdr  # noqa: E402

UNDEF = 0xFFFFFFFFFFFFFFFF
USER_BLOCK = 1024
SHAPE = atms_sdr.SHAPE


def pad8(b: bytes) -> bytes:
    return b + b"\x00" * (-len(b) % 8)


class Writer:
    def __init__(self) -> None:
        self.buf = bytearray(96)  # superblock placeholder at relative address 0

    def alloc(self, data: bytes) -> int:
        addr = len(self.buf)
        self.buf += pad8(data)
        return addr

    @staticmethod
    def message(mtype: int, payload: bytes) -> bytes:
        payload = pad8(payload)
        return struct.pack("<HHB3x", mtype, len(payload), 0) + payload

    def object_header(self, messages: list[bytes], split: bool = False) -> int:
        count = len(messages)
        if split and len(messages) > 1:
            tail = b"".join(messages[1:])
            cont_addr = self.alloc(tail)
            head = messages[0] + self.message(0x10, struct.pack("<QQ", cont_addr, len(tail)))
            count += 1
        else:
            head = b"".join(messages)
        return self.alloc(struct.pack("<BBHII4x", 1, 0, count, 1, len(head)) + head)

    def group(self, members: dict[str, int]) -> int:
        names = sorted(members)
        heap_data = bytearray(b"\x00" * 8)
        offsets = {}
        for n in names:
            offsets[n] = len(heap_data)
            heap_data += pad8(n.encode() + b"\x00")
        data_addr = self.alloc(bytes(heap_data))
        heap = self.alloc(b"HEAP" + bytes([0, 0, 0, 0]) + struct.pack("<QQQ", len(heap_data), UNDEF, data_addr))
        entries = b"".join(struct.pack("<QQII16x", offsets[n], members[n], 0, 0) for n in names)
        snod = self.alloc(b"SNOD" + bytes([1, 0]) + struct.pack("<H", len(names)) + entries)
        tree = self.alloc(b"TREE" + bytes([0, 0]) + struct.pack("<HQQ", 1, UNDEF, UNDEF)
                          + struct.pack("<QQQ", 0, snod, offsets[names[-1]]))
        return self.object_header([self.message(0x11, struct.pack("<QQ", tree, heap))])

    def dataset(self, raw_le: bytes, shape: tuple[int, ...], kind: str, element: int,
                filters=(2, 1), big_endian: bool = False, truncate: bool = False,
                split: bool = False, signed: bool = False) -> int:
        raw = raw_le
        if big_endian:
            raw = b"".join(raw_le[i:i + element][::-1] for i in range(0, len(raw_le), element))
        stream = raw
        for fid in filters:
            stream = h5v1.shuffle(stream, element) if fid == 2 else zlib.compress(stream, 5)
        if truncate:
            stream = stream[:-7]
        rank = len(shape) + 1
        chunk = self.alloc(stream)
        key0 = struct.pack("<II", len(stream), 0) + struct.pack(f"<{rank}Q", *([0] * rank))
        key1 = struct.pack("<II", 0, 0) + struct.pack(f"<{rank}Q", *shape, 0)
        btree = self.alloc(b"TREE" + bytes([1, 0]) + struct.pack("<HQQ", 1, UNDEF, UNDEF) + key0
                           + struct.pack("<Q", chunk) + key1)
        dataspace = struct.pack("<BBB5x", 1, len(shape), 0) + struct.pack(f"<{len(shape)}Q", *shape)
        if kind == "float":
            datatype = bytes([0x11, 0x21 if big_endian else 0x20, 0x1F, 0x00]) + struct.pack("<I", 4) \
                + struct.pack("<HHBBBBI", 0, 32, 23, 8, 0, 23, 127)
        else:
            bits0 = (0x01 if big_endian else 0x00) | (0x08 if signed else 0x00)
            datatype = bytes([0x10, bits0, 0x00, 0x00]) + struct.pack("<I", element) \
                + struct.pack("<HH", 0, 8 * element)
        pipeline = struct.pack("<BB6x", 1, len(filters))
        for fid in filters:
            value = element if fid == 2 else 5
            pipeline += struct.pack("<HHHHI4x", fid, 0, 1, 1, value)
        layout = struct.pack("<BBBQ", 3, 2, rank, btree) + struct.pack(f"<{rank}I", *shape, element)
        msgs = [self.message(0x01, dataspace), self.message(0x03, datatype),
                self.message(0x0B, pipeline), self.message(0x08, layout)]
        return self.object_header(msgs, split=split)

    def finish(self, root: int) -> bytes:
        eof = USER_BLOCK + len(self.buf)
        sb = h5v1.HDF5_SIGNATURE + bytes([0, 0, 0, 0, 0, 8, 8, 0]) + struct.pack("<HHI", 4, 16, 0)
        sb += struct.pack("<4Q", USER_BLOCK, UNDEF, eof, UNDEF)
        sb += struct.pack("<QQII16x", 0, root, 0, 0)
        assert len(sb) == 96
        self.buf[0:96] = sb
        user = b"<HDF_UserBlock><Platform_Short_Name>J01</Platform_Short_Name></HDF_UserBlock>"
        return user + b"\x00" * (USER_BLOCK - len(user)) + bytes(self.buf)


def make_file(variant: str, bt: bytes, factors: bytes = atms_sdr.FACTORS_BYTES, shape=SHAPE) -> bytes:
    w = Writer()
    kw = {"split": True}
    if variant == "bad_filter_order":
        kw["filters"] = (1, 2)
    elif variant == "truncated":
        kw["truncate"] = True
    elif variant == "big_endian":
        kw["big_endian"] = True
    elif variant == "signed":
        kw["signed"] = True
    members = {
        "BrightnessTemperature": w.dataset(bt, shape, "uint", 2, **kw),
        "BrightnessTemperatureFactors": w.dataset(factors, (2,), "float", 4),
        "QF20_ATMSSDR": w.dataset(bytes(range(12)), (3, 4), "uint", 1),
    }
    inner = w.group(members)
    all_data = w.group({"ATMS-SDR_All": inner})
    products = w.group({"ATMS-SDR": inner})
    root = w.group({"All_Data": all_data, "Data_Products": products})
    return w.finish(root)


def expect_failure(label: str, fn) -> None:
    try:
        fn()
    except (h5v1.H5Error, zlib.error, ValueError) as exc:
        print(f"selftest negative ok: {label}: {exc}")
        return
    raise SystemExit(f"selftest FAILED: {label} was not rejected")


def main() -> int:
    rng = random.Random(1234)
    n = atms_sdr.VALUE_COUNT
    codes = [rng.randrange(30000, 60000) for _ in range(n)]
    for i in range(0, 300):
        codes[i * 7] = 65528 + (i % 8)  # sprinkle every fill code
    bt = struct.pack(f"<{n}H", *codes)
    f = h5v1.H5File(make_file("good", bt))
    if f.base != USER_BLOCK:
        raise SystemExit("selftest FAILED: base address")
    got = atms_sdr.decode_granule(f)
    if got != bt:
        raise SystemExit("selftest FAILED: build decode bytes differ")
    alt = atms_sdr.verify_read(f, atms_sdr.BT_FIELD, SHAPE, ("uint", 2, "little"))
    if alt != bt:
        raise SystemExit("selftest FAILED: verify decode bytes differ")
    fac = atms_sdr.verify_read(f, atms_sdr.FACTORS_FIELD, (2,), ("float", 4, "little"))
    if fac != atms_sdr.FACTORS_BYTES:
        raise SystemExit("selftest FAILED: factors differ")
    print("selftest positive ok: synthetic uint16 cube + float32 factors decoded byte-exact (both paths)")

    expect_failure("missing path", lambda: f.resolve("/All_Data/ATMS-SDR_All/BrightnessTemperatureX"))
    expect_failure("wrong shape", lambda: f.read_single_chunk(atms_sdr.BT_FIELD, (12, 96, 21), ("uint", 2, "little")))
    for variant in ("bad_filter_order", "truncated", "big_endian", "signed"):
        g = h5v1.H5File(make_file(variant, bt))
        expect_failure(variant, lambda g=g: atms_sdr.decode_granule(g))
        expect_failure(variant + " (verify)", lambda g=g: atms_sdr.verify_read(g, atms_sdr.BT_FIELD, SHAPE, ("uint", 2, "little")))
    g = h5v1.H5File(make_file("good", bt, factors=struct.pack("<2f", 0.01, 0.0)))
    expect_failure("changed factors", lambda: atms_sdr.decode_granule(g))

    # value policy: fill codes counted, both classifiers agree, fill-dominated dropped
    s = atms_sdr.classify(bt)
    v = atms_sdr.verify_classify(bt)
    if s["fill"] != 300 or v["fill"] != 300 or len(s["fill_codes"]) != 8:
        raise SystemExit(f"selftest FAILED: fill classification {s['fill']} {v['fill']} {s['fill_codes']}")
    for k in ("fill", "low", "distinct_valid", "min", "max"):
        if s[k] != v[k]:
            raise SystemExit(f"selftest FAILED: classifiers disagree on {k}: {s[k]} {v[k]}")
    if not atms_sdr.keep_granule(s)[0]:
        raise SystemExit("selftest FAILED: lightly filled granule should be kept")
    heavy = struct.pack(f"<{n}H", *([65535] * (n // 2 + 1) + codes[: n - n // 2 - 1]))
    if atms_sdr.keep_granule(atms_sdr.classify(heavy))[0]:
        raise SystemExit("selftest FAILED: >50% fill granule should be dropped")
    flat = struct.pack(f"<{n}H", *([40000 + (i % 10) for i in range(n)]))
    if atms_sdr.keep_granule(atms_sdr.classify(flat))[0]:
        raise SystemExit("selftest FAILED: degenerate granule should be dropped")
    low = struct.pack("<4H", 100, 9928, 9929, 65530)
    if atms_sdr.classify(low)["low"] != 2 or atms_sdr.verify_classify(low)["low"] != 2:
        raise SystemExit("selftest FAILED: low-code count")
    print("selftest ok")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
