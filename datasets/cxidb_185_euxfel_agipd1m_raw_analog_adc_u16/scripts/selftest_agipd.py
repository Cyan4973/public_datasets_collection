#!/usr/bin/env python3
"""Synthetic self-test for agipd_h5.py (sparse RangeView + h5lite + targeted chunk descent).

Builds a small EuXFEL-shaped HDF5 file from scratch: superblock v2, version-2
object headers with compact hard links for
/INSTRUMENT/SPB_DET_AGIPD1M-1/DET/3CH0:xtdf/image/{data,cellId,trainId,pulseId},
uint16 data of shape (96, 2, 512, 128) chunked (32, 2, 512, 128) behind a
two-level v1 chunk B-tree, and (96, 1) uint16/uint64 side datasets behind
single-leaf B-trees.  Every chunk sits at an odd address and the chunks are
written out of order.  The test then checks that

* ``locate`` resolves every chunk address and the cellId/trainId/pulseId
  values through a full view and through a view holding only the byte
  ranges it recorded (exactly what download.sh fetches);
* the analog plane of frame k is ``addr + k*262144`` and is plane 0;
* reads outside the fetched ranges raise ``MissingRange``;
* corrupted or out-of-scope variants (wrong dtype, a filter pipeline,
  wrong chunk dims, a missing chunk, a broken checksum, a wrong channel
  name) are rejected.
Exit status 0 on success.
"""
from __future__ import annotations

import struct
import sys
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
import agipd_h5  # noqa: E402
import h5lite  # noqa: E402

U16 = bytes.fromhex("100000000200000000001000")
U64 = bytes.fromhex("100000000800000000004000")
I16 = bytes.fromhex("100800000200000000001000")
N_FRAMES = 96


def dataspace(dims):
    return bytes([2, len(dims), 0, 1]) + struct.pack(f"<{len(dims)}Q", *dims)


def message(mtype: int, payload: bytes) -> bytes:
    return struct.pack("<BHB", mtype, len(payload), 0) + payload


def ohdr(messages: list[tuple[int, bytes]]) -> bytes:
    body = b"".join(message(t, p) for t, p in messages)
    flags = 0x02  # 4-byte chunk size field
    head = b"OHDR" + bytes([2, flags]) + struct.pack("<I", len(body)) + body
    return head + struct.pack("<I", h5lite.lookup3(head))


def link(name: str, target: int) -> bytes:
    nb = name.encode()
    return bytes([1, 0x00, len(nb)]) + nb + struct.pack("<Q", target)


class Writer:
    def __init__(self):
        self.buf = bytearray(b"\x00" * 64)  # superblock placeholder

    def put(self, data: bytes, odd: bool = False) -> int:
        if odd and len(self.buf) % 2 == 0:
            self.buf += b"\xEE"
        addr = len(self.buf)
        self.buf += data
        return addr

    def patch(self, addr: int, data: bytes) -> None:
        self.buf[addr:addr + len(data)] = data


def tree_node(level: int, entries: list[tuple[int, tuple[int, ...], int]], final: tuple[int, ...]) -> bytes:
    out = b"TREE" + bytes([1, level]) + struct.pack("<H", len(entries)) + struct.pack("<QQ", h5lite.UNDEF, h5lite.UNDEF)
    for size, offs, child in entries:
        out += struct.pack("<II", size, 0) + struct.pack(f"<{len(offs)}Q", *offs) + struct.pack("<Q", child)
    out += struct.pack("<II", 0, 0) + struct.pack(f"<{len(final)}Q", *final)
    return out


def frame_values(frame: int, plane: int) -> bytes:
    base = 4000 + 37 * frame if plane == 0 else 6000 + frame
    vals = [(base + ((i * 2654435761) >> 20) % 900) & 0xFFFF for i in range(512 * 128)]
    return struct.pack("<65536H", *vals)


def build(*, data_type=U16, filters=False, chunk_dims=(32, 2, 512, 128, 2), drop_chunk=None,
          channel="3CH0:xtdf", corrupt_root=False) -> tuple[bytes, dict]:
    w = Writer()
    truth = {"data": {}, "cellId": {}, "trainId": {}, "pulseId": {}}
    n_chunks = N_FRAMES // 32
    # raw data chunks, written out of order at odd addresses
    for c in (2, 0, 1):
        chunk = b"".join(frame_values(c * 32 + k, p) for k in range(32) for p in (0, 1))
        truth["data"][c] = w.put(chunk, odd=True)
    side = {}
    for name, code, width in (("cellId", "H", 2), ("trainId", "Q", 8), ("pulseId", "Q", 8)):
        for c in (1, 2, 0):
            vals = []
            for k in range(32):
                f = c * 32 + k
                vals.append({"cellId": f % 40, "trainId": 1000 + f // 40, "pulseId": 4 * (f % 40)}[name])
            truth[name][c] = (w.put(struct.pack(f"<32{code}", *vals), odd=True), vals)
        entries = [(32 * width, (c * 32, 0, 0), truth[name][c][0]) for c in range(n_chunks) if not (name == "cellId" and c == drop_chunk)]
        side[name] = w.put(tree_node(0, entries, (N_FRAMES, 1, width)), odd=True)
    # two-level data B-tree: leaves {0,1} and {2}
    data_entries = [(32 * 262144, (c * 32, 0, 0, 0, 0), truth["data"][c]) for c in range(n_chunks) if c != drop_chunk]
    leaf_a = w.put(tree_node(0, [e for e in data_entries if e[1][0] < 64], (64, 0, 0, 0, 0)), odd=True)
    leaf_b = w.put(tree_node(0, [e for e in data_entries if e[1][0] >= 64], (N_FRAMES, 2, 512, 128, 2)), odd=True)
    root = w.put(tree_node(1, [(0, (0, 0, 0, 0, 0), leaf_a), (0, (64, 0, 0, 0, 0), leaf_b)], (N_FRAMES, 2, 512, 128, 2)), odd=True)

    def dataset(shape, dtype, btree, cdims):
        msgs = [(0x01, dataspace(shape)), (0x03, dtype),
                (0x08, bytes([3, 2, len(cdims)]) + struct.pack("<Q", btree) + struct.pack(f"<{len(cdims)}I", *cdims))]
        if filters:
            msgs.append((0x0B, bytes([2, 1]) + struct.pack("<HHH", 1, 0, 1) + struct.pack("<I", 4)))
        return w.put(ohdr(msgs))

    ds = {
        "data": dataset((N_FRAMES, 2, 512, 128), data_type, root, chunk_dims),
        "cellId": dataset((N_FRAMES, 1), U16, side["cellId"], (32, 1, 2)),
        "trainId": dataset((N_FRAMES, 1), U64, side["trainId"], (32, 1, 8)),
        "pulseId": dataset((N_FRAMES, 1), U64, side["pulseId"], (32, 1, 8)),
    }
    image = w.put(ohdr([(0x06, link(n, a)) for n, a in ds.items()]))
    chan = w.put(ohdr([(0x06, link("image", image))]))
    det = w.put(ohdr([(0x06, link(channel, chan))]))
    agipd = w.put(ohdr([(0x06, link("DET", det))]))
    inst = w.put(ohdr([(0x06, link("SPB_DET_AGIPD1M-1", agipd))]))
    rootg = w.put(ohdr([(0x06, link("INSTRUMENT", inst)), (0x06, link("METADATA", inst))]))
    sb = h5lite.HDF5_SIGNATURE + bytes([2, 8, 8, 0]) + struct.pack("<4Q", 0, h5lite.UNDEF, len(w.buf), rootg)
    sb += struct.pack("<I", h5lite.lookup3(sb))
    w.patch(0, sb)
    if corrupt_root:
        w.buf[rootg + 12] ^= 0x01
    return bytes(w.buf), truth


def expect_failure(label: str, func) -> None:
    try:
        func()
    except h5lite.H5Error:
        return
    raise AssertionError(f"expected failure: {label}")


def main() -> int:
    raw, truth = build()
    full = agipd_h5.RangeView(len(raw), {0: raw})
    for c in range(N_FRAMES // 32):
        rec: list = []
        view = agipd_h5.RangeView(len(raw), {0: raw}, recorder=rec)
        info = agipd_h5.locate(view, c)
        assert info["module"] == 3 and info["n_frames"] == N_FRAMES
        assert info["data_addr"] == truth["data"][c] and info["data_addr"] % 2 == 1
        for name in ("cellId", "trainId", "pulseId"):
            assert info[name] == truth[name][c][1], name
        # a view holding only the recorded ranges must resolve identically
        sparse = agipd_h5.RangeView(len(raw), {a: raw[a:b] for a, b in rec})
        info2 = agipd_h5.locate(sparse, c)
        assert info2 == info
        for k in (0, 5, 31):
            off = agipd_h5.analog_offset(info["data_addr"], k)
            assert raw[off:off + agipd_h5.ANALOG_BYTES] == frame_values(c * 32 + k, 0)
            assert raw[off + agipd_h5.ANALOG_BYTES:off + agipd_h5.FRAME_BYTES] == frame_values(c * 32 + k, 1)
        expect_failure("unfetched frame", lambda: sparse[info["data_addr"]:info["data_addr"] + 16])
    expect_failure("read past end", lambda: full.read(len(raw) - 2, len(raw) + 2))
    expect_failure("signed dtype", lambda: agipd_h5.locate(agipd_h5.RangeView(*[len(b := build(data_type=I16)[0]), {0: b}]), 0))
    expect_failure("filter pipeline", lambda: agipd_h5.locate(agipd_h5.RangeView(*[len(b := build(filters=True)[0]), {0: b}]), 0))
    expect_failure("chunk dims", lambda: agipd_h5.locate(agipd_h5.RangeView(*[len(b := build(chunk_dims=(16, 2, 512, 128, 2))[0]), {0: b}]), 0))
    expect_failure("missing chunk", lambda: agipd_h5.locate(agipd_h5.RangeView(*[len(b := build(drop_chunk=1)[0]), {0: b}]), 1))
    expect_failure("checksum", lambda: agipd_h5.locate(agipd_h5.RangeView(*[len(b := build(corrupt_root=True)[0]), {0: b}]), 0))
    expect_failure("channel name", lambda: agipd_h5.locate(agipd_h5.RangeView(*[len(b := build(channel="3CH1:xtdf")[0]), {0: b}]), 0))
    expect_failure("chunk beyond data", lambda: agipd_h5.locate(full, 3))
    print("selftest_agipd: ok")
    return 0


if __name__ == "__main__":
    sys.exit(main())
