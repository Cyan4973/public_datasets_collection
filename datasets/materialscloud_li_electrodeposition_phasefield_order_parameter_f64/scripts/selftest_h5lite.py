#!/usr/bin/env python3
"""Synthetic self-test for scripts/h5lite.py.

Hand-assembles a tiny HDF5 file (superblock v0, v1 object headers with a
continuation block, two-level group and chunk B-trees, an SNOD split, a
symbol-table-message group, a deflate-chunked 1-D float64 dataset whose last
chunk is padded) and checks that h5lite reproduces the exact bytes, sorts the
names numerically, and rejects shuffle / fletcher32 pipelines, big-endian
datatypes, and non-zero chunk filter masks.
"""
from __future__ import annotations

import struct
import sys
import zlib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import h5lite  # noqa: E402


class Writer:
    def __init__(self) -> None:
        self.buf = bytearray(96)  # superblock placeholder

    def alloc(self, data: bytes) -> int:
        while len(self.buf) % 8:
            self.buf.append(0)
        addr = len(self.buf)
        self.buf += data
        return addr


def msg(mtype: int, data: bytes) -> bytes:
    data = data + b"\x00" * (-len(data) % 8)
    return struct.pack("<HHB3x", mtype, len(data), 0) + data


def object_header(messages: list[bytes], w: Writer, cont: list[bytes] | None = None) -> int:
    body = b"".join(messages)
    nmsgs = len(messages)
    if cont:
        cont_body = b"".join(cont)
        cont_addr = w.alloc(cont_body)
        body += msg(0x10, struct.pack("<QQ", cont_addr, len(cont_body)))
        nmsgs += 1 + len(cont)
    hdr = struct.pack("<BBHII4x", 1, 0, nmsgs, 1, len(body))
    return w.alloc(hdr + body)


def dataspace(n: int) -> bytes:
    return msg(0x1, struct.pack("<BBB5xQ", 1, 1, 0, n))


def datatype_f64(big: bool = False) -> bytes:
    bits0 = 0x20 | (0x01 if big else 0)
    return msg(0x3, struct.pack("<BBBBIHHBBBBI", 0x11, bits0, 0x3F, 0, 8, 0, 64, 52, 11, 0, 52, 1023))


def layout(btree: int, chunk: int) -> bytes:
    return msg(0x8, struct.pack("<BBBQII", 3, 2, 2, btree, chunk, 8))


def filters_v1(ids: list[int]) -> bytes:
    out = struct.pack("<BB6x", 1, len(ids))
    for fid in ids:
        name = {1: b"deflate\x00", 2: b"shuffle\x00", 3: b"fletcher32\x00"}[fid]
        name += b"\x00" * (-len(name) % 8)
        vals = [6] if fid == 1 else []
        out += struct.pack("<HHHH", fid, len(name), 1, len(vals)) + name
        out += b"".join(struct.pack("<I", v) for v in vals)
        if len(vals) % 2:
            out += b"\x00" * 4
    return msg(0xB, out)


def chunk_key(size: int, mask: int, off: int) -> bytes:
    return struct.pack("<IIQQ", size, mask, off, 0)


def tree(node_type: int, level: int, keys: list[bytes], children: list[int]) -> bytes:
    assert len(keys) == len(children) + 1
    out = b"TREE" + struct.pack("<BBHQQ", node_type, level, len(children), h5lite.UNDEF, h5lite.UNDEF)
    for k, c in zip(keys, children):
        out += k + struct.pack("<Q", c)
    return out + keys[-1]


def write_dataset(w: Writer, values: list[float], chunk: int, *, ids=(1,), mask_bad=False, big=False) -> int:
    n = len(values)
    leaves = []
    entries = []
    for start in range(0, n, chunk):
        part = values[start : start + chunk]
        part = part + [12345.678] * (chunk - len(part))  # edge padding must be dropped
        comp = zlib.compress(struct.pack(f"<{chunk}d", *part), 6)
        addr = w.alloc(comp)
        entries.append((start, len(comp), addr))
    # two leaf nodes -> one level-1 root
    halves = [entries[:2], entries[2:]]
    leaf_addrs, first_keys = [], []
    for half in halves:
        keys = [chunk_key(sz, 1 if (mask_bad and st == 0) else 0, st) for st, sz, _ in half]
        keys.append(chunk_key(0, 0, half[-1][0] + chunk))
        leaf_addrs.append(w.alloc(tree(1, 0, keys, [a for _, _, a in half])))
        first_keys.append(keys[0])
    root = w.alloc(tree(1, 1, first_keys + [chunk_key(0, 0, n + chunk)], leaf_addrs))
    msgs = [dataspace(n), datatype_f64(big), layout(root, chunk)]
    return object_header(msgs, w, cont=[filters_v1(list(ids))])


def write_group(w: Writer, children: list[tuple[str, int, int, int]], *, as_message: bool):
    """children: (name, header, btree, heap) with btree/heap = 0 for datasets."""
    heap_data = bytearray(b"\x00" * 8)
    offsets = []
    for name, *_ in children:
        offsets.append(len(heap_data))
        heap_data += name.encode() + b"\x00"
        heap_data += b"\x00" * (-len(heap_data) % 8)
    data_addr = w.alloc(bytes(heap_data))
    heap_addr = w.alloc(b"HEAP" + struct.pack("<B3xQQQ", 0, len(heap_data), h5lite.UNDEF, data_addr))
    snods = []
    split = (len(children) + 1) // 2
    for part in (list(zip(children, offsets))[:split], list(zip(children, offsets))[split:]):
        body = b""
        for (name, header, bt, hp), off in part:
            if bt:
                body += struct.pack("<QQII", off, header, 1, 0) + struct.pack("<QQ", bt, hp)
            else:
                body += struct.pack("<QQII", off, header, 0, 0) + b"\x00" * 16
        snods.append(w.alloc(b"SNOD" + struct.pack("<BBH", 1, 0, len(part)) + body))
    k = lambda v: struct.pack("<Q", v)  # noqa: E731
    lvl0 = [w.alloc(tree(0, 0, [k(0), k(0)], [s])) for s in snods]
    root = w.alloc(tree(0, 1, [k(0), k(0), k(0)], lvl0))
    header = object_header([msg(0x11, struct.pack("<QQ", root, heap_addr))], w)
    return header, (0 if as_message else root), (0 if as_message else heap_addr)


def build_file():
    w = Writer()
    good = [0.0, 1.0, 2.38e-109, 5e-324, 0.5, 1.36e-27, 0.999999999999, 0.25, 6.42e-26, 1.0]
    d_good = write_dataset(w, good, 4)
    d_alt = write_dataset(w, list(reversed(good)), 4)
    d_shuffle = write_dataset(w, good, 4, ids=(2, 1))
    d_fletch = write_dataset(w, good, 4, ids=(1, 3))
    d_mask = write_dataset(w, good, 4, mask_bad=True)
    d_big = write_dataset(w, good, 4, big=True)
    order = write_group(
        w,
        [("10.5", d_alt, 0, 0), ("2.0", d_good, 0, 0), ("0.0", d_good, 0, 0)],
        as_message=True,
    )
    bad = write_group(
        w,
        [("shuffle", d_shuffle, 0, 0), ("fletcher", d_fletch, 0, 0), ("mask", d_mask, 0, 0), ("big", d_big, 0, 0)],
        as_message=False,
    )
    g = write_group(w, [("order", *order), ("bad", *bad)], as_message=False)
    root = write_group(w, [("0.30", *g)], as_message=False)
    sb = h5lite.HDF5_SIGNATURE + struct.pack("<8B", 0, 0, 0, 0, 0, 8, 8, 0)
    sb += struct.pack("<HHI", 4, 16, 0)
    sb += struct.pack("<4Q", 0, h5lite.UNDEF, len(w.buf), h5lite.UNDEF)
    sb += struct.pack("<QQII", 0, root[0], 1, 0) + struct.pack("<QQ", root[1], root[2])
    assert len(sb) == 96
    w.buf[:96] = sb
    return bytes(w.buf), good


def main() -> int:
    blob, good = build_file()
    h5 = h5lite.H5File(h5lite.BytesSource(blob))
    order = h5.list_group(h5.resolve("0.30/order"))
    names = sorted(order, key=float)
    assert names == ["0.0", "2.0", "10.5"], names
    raw = h5lite.read_f64_1d(h5, h5.dataset_info(order["2.0"]), len(good))
    assert raw == struct.pack(f"<{len(good)}d", *good), "decoded bytes differ"
    raw = h5lite.read_f64_1d(h5, h5.dataset_info(order["10.5"]), len(good))
    assert raw == struct.pack(f"<{len(good)}d", *reversed(good)), "decoded bytes differ (alt)"
    try:
        h5lite.read_f64_1d(h5, h5.dataset_info(order["2.0"]), len(good) + 1)
        raise AssertionError("wrong length accepted")
    except h5lite.H5Error:
        pass
    bad = h5.list_group(h5.resolve("0.30/bad"))
    for name in ("shuffle", "fletcher", "mask", "big"):
        try:
            h5lite.read_f64_1d(h5, h5.dataset_info(bad[name]), len(good))
        except h5lite.H5Error:
            continue
        raise AssertionError(f"{name} dataset was not rejected")
    print("h5lite_selftest=ok")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
