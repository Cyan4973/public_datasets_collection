#!/usr/bin/env python3
"""Synthetic self-test for h5v1.py and the cris_sdr.py value policy.

Writes a tiny HDF5 file in memory with the same structural subset as IDPS SDR
granules (1024-byte user block, superblock v0 with base address = user block
size, v1 object headers with a continuation block, nested symbol-table groups,
single-chunk float32 datasets with shuffle(4)+deflate and a v1 chunk B-tree)
and checks the reader returns the exact float32 bytes. Negative cases check
that wrong filter order, a truncated deflate stream, wrong shape and a
big-endian datatype are rejected.
"""
from __future__ import annotations

import random
import struct
import sys
import zlib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import h5v1  # noqa: E402
import cris_sdr  # noqa: E402

UNDEF = 0xFFFFFFFFFFFFFFFF
USER_BLOCK = 1024


def pad8(b: bytes) -> bytes:
    return b + b"\x00" * (-len(b) % 8)


class Writer:
    def __init__(self) -> None:
        self.buf = bytearray(96)  # superblock placeholder at relative address 0

    def alloc(self, data: bytes) -> int:
        addr = len(self.buf)
        self.buf += pad8(data)
        return addr

    def reserve(self, size: int) -> int:
        addr = len(self.buf)
        self.buf += b"\x00" * ((size + 7) // 8 * 8)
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

    def dataset(self, values: list[float], shape: tuple[int, ...], filters=(2, 1),
                big_endian: bool = False, truncate: bool = False, split: bool = False) -> int:
        raw = struct.pack(f"{'>' if big_endian else '<'}{len(values)}f", *values)
        stream = raw
        for fid in filters:
            stream = h5v1.shuffle(stream, 4) if fid == 2 else zlib.compress(stream, 5)
        if truncate:
            stream = stream[:-7]
        rank = len(shape) + 1
        chunk = self.alloc(stream)
        key0 = struct.pack("<II", len(stream), 0) + struct.pack(f"<{rank}Q", *([0] * rank))
        key1 = struct.pack("<II", 0, 0) + struct.pack(f"<{rank}Q", *shape, 0)
        btree = self.alloc(b"TREE" + bytes([1, 0]) + struct.pack("<HQQ", 1, UNDEF, UNDEF) + key0
                           + struct.pack("<Q", chunk) + key1)
        dataspace = struct.pack("<BBB5x", 1, len(shape), 0) + struct.pack(f"<{len(shape)}Q", *shape)
        datatype = bytes([0x11, 0x21 if big_endian else 0x20, 0x1F, 0x00]) + struct.pack("<I", 4) \
            + struct.pack("<HHBBBBI", 0, 32, 23, 8, 0, 23, 127)
        pipeline = struct.pack("<BB6x", 1, len(filters))
        for fid in filters:
            value = 4 if fid == 2 else 5
            pipeline += struct.pack("<HHHHI4x", fid, 0, 1, 1, value)
        layout = struct.pack("<BBBQ", 3, 2, rank, btree) + struct.pack(f"<{rank}I", *shape, 4)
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


def make_file(variant: str, data: dict[str, list[float]], shapes: dict[str, tuple[int, ...]]) -> bytes:
    w = Writer()
    members = {}
    for i, (name, values) in enumerate(sorted(data.items())):
        kwargs = {"split": i % 2 == 0}
        if name == "ES_RealMW":
            if variant == "bad_filter_order":
                kwargs["filters"] = (1, 2)
            elif variant == "truncated":
                kwargs["truncate"] = True
            elif variant == "big_endian":
                kwargs["big_endian"] = True
        members[name] = w.dataset(values, shapes[name], **kwargs)
    members["QF3_CRISSDR"] = w.dataset([0.0] * 6, (2, 3))
    inner = w.group(members)
    all_data = w.group({"CrIS-FS-SDR_All": inner})
    products = w.group({"Dummy": inner})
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
    shapes = {"ES_RealLW": (2, 3, 4, 7), "ES_RealMW": (2, 3, 4, 5), "ES_RealSW": (2, 3, 4, 3)}
    data = {}
    for name, shape in shapes.items():
        n = 1
        for d in shape:
            n *= d
        data[name] = [struct.unpack("<f", struct.pack("<f", rng.uniform(-0.05, 120.0)))[0] for _ in range(n)]
    raw = make_file("good", data, shapes)
    f = h5v1.H5File(raw)
    if f.base != USER_BLOCK:
        raise SystemExit("selftest FAILED: base address")
    for name, shape in shapes.items():
        got = f.read_single_chunk_float32(f"/All_Data/CrIS-FS-SDR_All/{name}", shape)
        if got != struct.pack(f"<{len(data[name])}f", *data[name]):
            raise SystemExit(f"selftest FAILED: {name} bytes differ")
        info = f.dataset(f.resolve(f"/All_Data/CrIS-FS-SDR_All/{name}"))
        chunks = f.chunks(info["chunk_btree"], len(shape) + 1)
        size, _m, _o, absolute = chunks[0]
        alt = cris_sdr.verify_unshuffle(zlib.decompress(bytes(f.raw[absolute:absolute + size])))
        if alt != got:
            raise SystemExit(f"selftest FAILED: verify unshuffle differs for {name}")
    print("selftest positive ok: 3 synthetic datasets decoded byte-exact (both decode paths)")
    expect_failure("missing path", lambda: f.resolve("/All_Data/CrIS-FS-SDR_All/ES_RealXX"))
    expect_failure("wrong shape", lambda: f.read_single_chunk_float32("/All_Data/CrIS-FS-SDR_All/ES_RealLW", (2, 3, 4, 8)))
    for variant in ("bad_filter_order", "truncated", "big_endian"):
        g = h5v1.H5File(make_file(variant, data, shapes))
        expect_failure(variant, lambda g=g: g.read_single_chunk_float32("/All_Data/CrIS-FS-SDR_All/ES_RealMW", shapes["ES_RealMW"]))

    # value policy: sentinels counted, NaN / out-of-range fatal, fill-dominated dropped
    good = [i / 40.0 for i in range(5000)]
    s = cris_sdr.classify(struct.pack("<5000f", *good))
    if s["fill"] != 0 or s["distinct_valid"] != 5000:
        raise SystemExit(f"selftest FAILED: classify clean {s}")
    with_fill = good[:]
    for i in range(0, 1200):
        with_fill[i] = (-999.3, -999.5, -999.8, -9999.0)[i % 4]
    payload = struct.pack("<5000f", *with_fill)
    s = cris_sdr.classify(payload)
    v = cris_sdr.verify_classify(payload)
    if s["fill"] != 1200 or v["fill"] != 1200 or s["min"] != v["min"] or s["max"] != v["max"]:
        raise SystemExit(f"selftest FAILED: sentinel classification {s} {v}")
    if not cris_sdr.keep_granule([s])[0]:
        raise SystemExit("selftest FAILED: 24% fill granule should be kept")
    heavy = [-999.8] * 3000 + good[:2000]
    if cris_sdr.keep_granule([cris_sdr.classify(struct.pack("<5000f", *heavy))])[0]:
        raise SystemExit("selftest FAILED: 60% fill granule should be dropped")
    expect_failure("NaN value", lambda: cris_sdr.classify(struct.pack("<3f", 1.0, float("nan"), 2.0)))
    expect_failure("NaN value (verify)", lambda: cris_sdr.verify_classify(struct.pack("<3f", 1.0, float("nan"), 2.0)))
    expect_failure("out-of-range value", lambda: cris_sdr.classify(struct.pack("<2f", 1.0, -500.0)))
    expect_failure("out-of-range value (verify)", lambda: cris_sdr.verify_classify(struct.pack("<2f", 1.0, 900.0)))
    print("selftest ok")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
