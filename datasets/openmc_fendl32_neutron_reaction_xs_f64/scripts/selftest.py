#!/usr/bin/env python3
"""Self-test for openmc_h5.py on hand-built synthetic HDF5 files.

A minimal superblock-v0 writer lays out the same structure OpenMC writes
(/<Nuc>/energy/294K, /<Nuc>/reactions/reaction_002/294K/xs with an int64
``threshold_idx`` attribute), with the xs dataset's object header split by a
continuation message and the reactions group spread over two SNOD leaves
under a level-1 B-tree. The test checks that decoded values are bit-exact,
attributes decode, and that compact/chunked layouts and filter pipelines
raise instead of being guessed.
"""
from __future__ import annotations

import math
import struct
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from openmc_h5 import H5Error, Reader  # noqa: E402

UNDEF = 0xFFFFFFFFFFFFFFFF


def pad8(b: bytes) -> bytes:
    return b + b"\x00" * ((-len(b)) % 8)


def msg(mtype: int, body: bytes, flags: int = 0) -> bytes:
    body = pad8(body)
    return struct.pack("<HHB3x", mtype, len(body), flags) + body


def dataspace(n: int | None) -> bytes:
    if n is None:
        return struct.pack("<BBB5x", 1, 0, 0)
    return struct.pack("<BBB5xQ", 1, 1, 0, n)


DT_F64 = struct.pack("<BBBBI", 0x11, 0x20, 63, 0, 8) + struct.pack("<HHBBBBI", 0, 64, 52, 11, 0, 52, 1023)
DT_I64 = struct.pack("<BBBBI", 0x10, 0x08, 0, 0, 8) + struct.pack("<HH", 0, 64)


def attribute(name: str, value: int) -> bytes:
    nm = name.encode() + b"\x00"
    ds = dataspace(None)
    return (struct.pack("<BBHHH", 1, 0, len(nm), len(DT_I64), len(ds))
            + pad8(nm) + pad8(DT_I64) + pad8(ds) + struct.pack("<q", value))


class Writer:
    def __init__(self) -> None:
        self.buf = bytearray(96)

    def alloc(self, data: bytes) -> int:
        while len(self.buf) % 8:
            self.buf.append(0)
        addr = len(self.buf)
        self.buf += data
        return addr

    def reserve(self, n: int) -> int:
        return self.alloc(b"\x00" * n)

    def patch(self, addr: int, data: bytes) -> None:
        self.buf[addr: addr + len(data)] = data

    def object_header(self, messages: list[bytes], split: int | None = None) -> int:
        if split is None:
            body = b"".join(messages)
            return self.alloc(struct.pack("<BBHII4x", 1, 0, len(messages), 1, len(body)) + body)
        tail = b"".join(messages[split:])
        tail_addr = self.alloc(tail)
        head = b"".join(messages[:split]) + msg(0x0010, struct.pack("<QQ", tail_addr, len(tail)))
        return self.alloc(struct.pack("<BBHII4x", 1, 0, len(messages) + 1, 1, len(head)) + head)

    def group(self, links: dict[str, int], leaves: int = 1) -> int:
        names = sorted(links)
        heap_data = bytearray(b"\x00" * 8)
        offsets = {}
        for n in names:
            offsets[n] = len(heap_data)
            heap_data += pad8(n.encode() + b"\x00")
        heap_data_addr = self.alloc(bytes(heap_data))
        heap = self.alloc(b"HEAP" + bytes([0, 0, 0, 0]) + struct.pack("<QQQ", len(heap_data), UNDEF, heap_data_addr))
        per = max(1, math.ceil(len(names) / leaves))
        chunks = [names[i:i + per] for i in range(0, len(names), per)]
        snods = []
        for chunk in chunks:
            entries = b"".join(struct.pack("<QQII16x", offsets[n], links[n], 0, 0) for n in chunk)
            snods.append((offsets[chunk[-1]], self.alloc(b"SNOD" + bytes([1, 0]) + struct.pack("<H", len(chunk)) + entries)))

        def node(level: int, children: list[tuple[int, int]]) -> int:
            body = struct.pack("<Q", 0)
            for key, child in children:
                body += struct.pack("<QQ", child, key)
            return self.alloc(b"TREE" + struct.pack("<BBHQQ", 0, level, len(children), UNDEF, UNDEF) + body)

        if len(snods) == 1:
            btree = node(0, snods)
        else:
            leaf_nodes = [(key, node(0, [(key, addr)])) for key, addr in snods]
            btree = node(1, leaf_nodes)
        return self.object_header([msg(0x0011, struct.pack("<QQ", btree, heap))])

    def dataset(self, values: list[float], attrs: dict[str, int], layout_class: int = 1,
                split: bool = False, filters: bool = False) -> int:
        raw = struct.pack(f"<{len(values)}d", *values)
        data_addr = self.alloc(raw)
        if layout_class == 1:
            layout = struct.pack("<BBQQ", 3, 1, data_addr, len(raw))
        elif layout_class == 0:
            layout = struct.pack("<BBH", 3, 0, len(raw)) + raw
        else:
            layout = struct.pack("<BBBQII", 3, 2, 2, data_addr, len(values), 8)
        messages = [msg(0x0001, dataspace(len(values))), msg(0x0003, DT_F64, 1), msg(0x0008, layout)]
        if filters:
            messages.append(msg(0x000B, struct.pack("<BB6x", 1, 0)))
        messages += [msg(0x000C, attribute(k, v)) for k, v in attrs.items()]
        return self.object_header(messages, split=2 if split else None)

    def finish(self, root_links: dict[str, int]) -> bytes:
        root = self.group(root_links)
        sb = bytearray(b"\x89HDF\r\n\x1a\n" + bytes([0, 0, 0, 0, 0, 8, 8, 0]) + struct.pack("<HHI", 4, 16, 0))
        sb += struct.pack("<QQQQ", 0, UNDEF, len(self.buf), UNDEF)
        sb += struct.pack("<QQII16x", 0, root, 0, 0)
        assert len(sb) == 96
        self.patch(0, bytes(sb))
        return bytes(self.buf)


def make_file(xs_layout: int = 1, filters: bool = False) -> tuple[bytes, list[float], list[float], list[float]]:
    w = Writer()
    energy = [1e-5 * (1.07 ** i) for i in range(1500)]
    xs2 = [20.0 / math.sqrt(e) + 3.123456 for e in energy]
    xs102 = [0.33 / math.sqrt(e) for e in energy[7:]]
    e_ds = w.dataset(energy, {})
    energy_g = w.group({"294K": e_ds})
    kts = w.group({"294K": w.dataset([0.0253], {})})
    r2 = w.group({"294K": w.group({"xs": w.dataset(xs2, {"threshold_idx": 0}, layout_class=xs_layout, filters=filters)})})
    r102 = w.group({"294K": w.group({"xs": w.dataset(xs102, {"threshold_idx": 7}, split=True)})})
    r16 = w.group({"294K": w.group({"xs": w.dataset([1.0, 2.0], {"threshold_idx": 1498})})})
    reactions = w.group({"reaction_002": r2, "reaction_016": r16, "reaction_102": r102}, leaves=2)
    nuc = w.group({"energy": energy_g, "kTs": kts, "reactions": reactions})
    return w.finish({"Zz99": nuc}), energy, xs2, xs102


def main() -> int:
    buf, energy, xs2, xs102 = make_file()
    r = Reader(buf)
    assert list(r.group_links(r.root_oh)) == ["Zz99"]
    assert sorted(r.group_links(r.resolve("/Zz99/reactions"))) == ["reaction_002", "reaction_016", "reaction_102"]
    e = r.read_dataset("/Zz99/energy/294K")
    assert e.shape == (1500,) and e.raw == struct.pack("<1500d", *energy)
    d2 = r.read_dataset("/Zz99/reactions/reaction_002/294K/xs")
    assert d2.raw == struct.pack(f"<{len(xs2)}d", *xs2) and d2.attrs == {"threshold_idx": 0}
    d102 = r.read_dataset("/Zz99/reactions/reaction_102/294K/xs")
    assert d102.continuation_count == 1
    assert d102.attrs == {"threshold_idx": 7}
    assert d102.raw == struct.pack(f"<{len(xs102)}d", *xs102)
    assert e.shape[0] - d102.attrs["threshold_idx"] == d102.shape[0]
    assert not r.has("/Zz99/reactions/reaction_103")
    for kwargs, label in (({"xs_layout": 0}, "compact"), ({"xs_layout": 2}, "chunked"), ({"filters": True}, "filter")):
        bad, *_ = make_file(**kwargs)
        try:
            Reader(bad).read_dataset("/Zz99/reactions/reaction_002/294K/xs")
        except H5Error as exc:
            print(f"selftest_reject_{label}=ok ({exc})")
        else:
            raise SystemExit(f"selftest: {label} layout was not rejected")
    truncated = buf[:-8]
    try:
        Reader(truncated)
    except H5Error:
        print("selftest_reject_truncated=ok")
    else:
        raise SystemExit("selftest: truncated file was not rejected")
    print("selftest=ok")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
