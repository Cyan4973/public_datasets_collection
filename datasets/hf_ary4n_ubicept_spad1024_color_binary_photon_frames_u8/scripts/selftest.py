#!/usr/bin/env python3
"""Self-test for spad_h5.py and the frame selection in fetch_frames.py.

Writes a synthetic HDF5 file by hand (superblock v0, v1 object headers,
old-style groups with a 3-level v1 B-tree using leaf K = internal K = 2,
SNODs, local heaps, a continuation message, contiguous uint8 datasets with a
fixed-string 'metadata' attribute, one dataset with a variable-length string
attribute in a GCOL global heap) mirroring the Ubicept layout
/capture_integrated/raw_hdf5/<6-digit chunk id>. Then checks that:
  * full enumeration and B-tree descent return every name and address
  * missing names return None
  * dataset_info decodes dims, dtype, layout and both attribute encodings
  * fetch_frames.do_scene skips frame_dropped and all-zero chunks, honours
    gaps in chunk ids, and stores byte-exact frames with correct sha256/p1.
Runs in a temporary directory; prints OK on success.
"""
from __future__ import annotations

import hashlib
import json
import random
import struct
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import fetch_frames  # noqa: E402
import spad_h5  # noqa: E402

LEAF_K = 2
INTERNAL_K = 2
FRAME = 1024 * 1024


def pad8(b: bytes) -> bytes:
    return b + b"\x00" * ((-len(b)) % 8)


class Writer:
    def __init__(self):
        self.buf = bytearray(b"\x00" * 96)

    def alloc(self, data: bytes) -> int:
        while len(self.buf) % 8:
            self.buf += b"\x00"
        off = len(self.buf)
        self.buf += data
        return off

    def reserve(self, n: int) -> int:
        return self.alloc(b"\x00" * n)

    def put(self, off: int, data: bytes) -> None:
        self.buf[off:off + len(data)] = data


def msg(mtype: int, body: bytes) -> bytes:
    body = pad8(body)
    return struct.pack("<HHB3x", mtype, len(body), 0) + body


def obj_header(w: Writer, msgs: list[bytes], split: int | None = None) -> int:
    """Write a v1 object header; with split, messages[split:] go to a continuation block."""
    if split is None:
        first, rest = msgs, []
    else:
        first, rest = msgs[:split], msgs[split:]
    cont_body_len = 16
    first_bytes = b"".join(first)
    if rest:
        first_bytes += struct.pack("<HHB3x", 0x10, cont_body_len, 0) + b"\x00" * 16
    nmsgs = len(msgs) + (1 if rest else 0)
    addr = w.alloc(struct.pack("<BBHII4x", 1, 0, nmsgs, 1, len(first_bytes)) + first_bytes)
    if rest:
        rest_bytes = b"".join(rest)
        caddr = w.alloc(rest_bytes)
        cpos = addr + 16 + len(b"".join(first)) + 8
        w.put(cpos, struct.pack("<QQ", caddr, len(rest_bytes)))
    return addr


def write_group(w: Writer, entries: list[tuple[str, int, int]]) -> tuple[int, int]:
    """entries: (name, obj_addr, cache_type) -> returns (btree_addr, heap_addr)."""
    entries = sorted(entries)
    heap = bytearray(b"\x00" * 8)  # offset 0 = empty string
    offs = {}
    for name, _a, _c in entries:
        offs[name] = len(heap)
        heap += pad8(name.encode() + b"\x00")
    heap += b"\x00" * 16  # trailing free block
    seg = w.alloc(bytes(heap))
    heap_addr = w.alloc(b"HEAP" + b"\x00" * 4 + struct.pack("<QQQ", len(heap), len(heap) - 16, seg))
    cap = 2 * LEAF_K
    snods = []
    for i in range(0, max(len(entries), 1), cap):
        chunk = entries[i:i + cap]
        body = b"SNOD" + struct.pack("<BBH", 1, 0, len(chunk))
        for name, obj, ct in chunk:
            body += struct.pack("<QQII", offs[name], obj, ct, 0) + b"\x00" * 16
        body += b"\x00" * (40 * (cap - len(chunk)))
        if chunk:
            snods.append((w.alloc(body), offs[chunk[-1][0]]))
    node_size = 24 + (2 * INTERNAL_K + 1) * 8 + 2 * INTERNAL_K * 8

    def node(level: int, kids: list[tuple[int, int]]) -> int:
        body = b"TREE" + struct.pack("<BBH", 0, level, len(kids)) + struct.pack("<QQ", 2**64 - 1, 2**64 - 1)
        body += struct.pack("<Q", 0)
        for addr, key in kids:
            body += struct.pack("<QQ", addr, key)
        body += b"\x00" * (node_size - len(body))
        return w.alloc(body)

    level = 0
    kids = snods
    while True:
        cap_n = 2 * INTERNAL_K
        groups = [kids[i:i + cap_n] for i in range(0, len(kids), cap_n)] or [[]]
        nodes = [(node(level, g), g[-1][1] if g else 0) for g in groups]
        if len(nodes) == 1:
            return nodes[0][0], heap_addr
        kids = nodes
        level += 1


def group_header(w: Writer, entries) -> int:
    bt, hp = write_group(w, entries)
    return obj_header(w, [msg(0x11, struct.pack("<QQ", bt, hp))])


def attr_fixed(name: str, text: str) -> bytes:
    nb = name.encode() + b"\x00"
    tb = text.encode()
    dt = struct.pack("<B3sI", 0x13, b"\x00\x00\x00", len(tb))
    ds = struct.pack("<BBBB4x", 1, 0, 0, 0)  # scalar
    body = struct.pack("<BBHHH", 1, 0, len(nb), len(dt), len(ds)) + pad8(nb) + pad8(dt) + pad8(ds) + tb
    return msg(0x0C, body)


def attr_vlen(w: Writer, name: str, text: str) -> bytes:
    tb = text.encode()
    obj = struct.pack("<HHIQ", 1, 1, 0, len(tb)) + pad8(tb)
    coll_size = max(4096, 16 + len(obj) + 16)
    coll = b"GCOL" + struct.pack("<B3xQ", 1, coll_size) + obj
    coll += b"\x00" * (coll_size - len(coll))
    caddr = w.alloc(coll)
    nb = name.encode() + b"\x00"
    dt = struct.pack("<B3sI", 0x19, b"\x01\x00\x00", 16) + struct.pack("<B3sI", 0x13, b"\x00\x00\x00", 1)
    ds = struct.pack("<BBBB", 2, 0, 0, 0)
    body = struct.pack("<BBHHHB", 3, 0, len(nb), len(dt), len(ds), 0) + nb + dt + ds
    body += struct.pack("<IQI", len(tb), caddr, 1)
    return msg(0x0C, body)


def dataset(w: Writer, data: bytes, meta: dict, vlen: bool, split: bool) -> int:
    ds = struct.pack("<BBBB4x", 1, 4, 0, 0) + struct.pack("<QQQQ", 1024, 1024, 1, 1)
    dt = struct.pack("<B3sI", 0x10, b"\x00\x00\x00", 1) + struct.pack("<HH", 0, 8)
    layout_pos = None
    m_attr = attr_vlen(w, "metadata", json.dumps(meta)) if vlen else attr_fixed("metadata", json.dumps(meta))
    msgs = [msg(0x01, ds), msg(0x03, dt), msg(0x08, struct.pack("<BBQQ", 3, 1, 0, FRAME)), m_attr]
    addr = obj_header(w, msgs, split=2 if split else None)
    daddr = w.alloc(data)
    # patch the layout address: find the layout message wherever it landed
    raw = bytes(w.buf)
    pat = struct.pack("<BBQQ", 3, 1, 0, FRAME)
    layout_pos = raw.rfind(pat, 0, daddr)
    w.put(layout_pos + 2, struct.pack("<Q", daddr))
    return addr


def make_file(path: Path) -> dict:
    rnd = random.Random(1234)
    w = Writer()
    ids = [i for i in range(60) if i not in (7, 8, 23, 41)]  # gaps
    expected = {}
    entries = []
    for n, cid in enumerate(ids):
        name = f"{cid:06d}"
        dropped = cid in (0, 12, 13)
        zero = cid in (27,)
        if dropped or zero:
            data = bytes(FRAME)
        else:
            p = 0.05 + 0.4 * rnd.random()
            data = bytes(1 if rnd.random() < p else 0 for _ in range(4096)) * 256
        meta = {"cfa_pattern": "BGGR", "end_of_stream": cid == ids[-1], "height": 1024, "width": 1024,
                "id": cid, "num_channels": 1, "num_frames": 1, "type_id": "FramesChunkUInt8",
                "polycam_metadata": {"frame_dropped": dropped, "num_integrated_binary_frames": 1,
                                     "exposure_length_ns": 1005, "timestamp": 1000 + cid,
                                     "device_info": {"type": "SPAD1024S"}}}
        addr = dataset(w, data, meta, vlen=(cid in (19, 33)), split=(cid % 5 == 0))
        expected[name] = (addr, hashlib.sha256(data).hexdigest(), data.count(1), dropped or zero)
        entries.append((name, addr, 0))
    inner = group_header(w, entries)
    mid = group_header(w, [("raw_hdf5", inner, 1)])
    root_bt, root_hp = write_group(w, [("capture_integrated", mid, 1)])
    root = obj_header(w, [msg(0x11, struct.pack("<QQ", root_bt, root_hp))])
    eof = len(w.buf)
    sb = b"\x89HDF\r\n\x1a\n" + struct.pack("<BBBBBBBBHHI", 0, 0, 0, 0, 0, 8, 8, 0, LEAF_K, INTERNAL_K, 0)
    sb += struct.pack("<QQQQ", 0, 2**64 - 1, eof, 2**64 - 1)
    sb += struct.pack("<QQII", 0, root, 1, 0) + struct.pack("<QQ", root_bt, root_hp)
    w.put(0, sb)
    path.write_bytes(bytes(w.buf))
    return expected


class LocalRemote:
    def __init__(self, path: Path):
        self.data = path.read_bytes()
        self.size = len(self.data)
        self.requests = 0
        self.bytes = 0

    def fetch(self, off: int, n: int, dest: Path | None = None) -> bytes:
        self.requests += 1
        self.bytes += n
        out = self.data[off:off + n]
        if dest is not None:
            dest.write_bytes(out)
        return out


def main() -> int:
    with tempfile.TemporaryDirectory(prefix="spad_selftest_") as td:
        td = Path(td)
        h5 = td / "synthetic.h5"
        expected = make_file(h5)
        data = h5.read_bytes()
        f = spad_h5.H5File(spad_h5.BlockCache(lambda o, n: data[o:o + n], 4096, len(data)))
        assert f.eof == len(data)
        g = f.resolve(fetch_frames.GROUP_PATH)
        listed = {n: a for n, a, _c in f.list_group(g)}
        assert listed == {k: v[0] for k, v in expected.items()}, "enumeration mismatch"
        for name, (addr, sha, ones, bad) in expected.items():
            assert f.lookup(g, name) == addr, f"lookup {name}"
            info = f.dataset_info(addr)
            md = spad_h5.parse_metadata_attr(info)
            assert info["dims"] == [1024, 1024, 1, 1] and info["data_size"] == FRAME
            assert md["id"] == int(name)
            blk = data[info["data_addr"]:info["data_addr"] + FRAME]
            assert hashlib.sha256(blk).hexdigest() == sha
        for missing in ("000007", "000023", "999999", "000000x", "00"):
            assert f.lookup(g, missing) is None, f"missing {missing}"
        assert f.group_max_name(g) == max(expected)

        # frame selection through fetch_frames.do_scene on a local remote
        out = td / "out"
        rem = LocalRemote(h5)
        orig = fetch_frames.SCENES.copy()
        fetch_frames.SCENES["synthetic"] = (rem.size, "0" * 64)
        fetch_frames.MIN_NAMES = 10
        try:
            fetch_frames.do_scene("synthetic", out, 8, remote=rem)
            fetch_frames.do_scene("synthetic", out, 8, remote=rem)  # resume: no-op
        finally:
            fetch_frames.SCENES.clear()
            fetch_frames.SCENES.update(orig)
        recs = [json.loads(x) for x in (out / "synthetic" / "frames.jsonl").read_text().splitlines()]
        assert len(recs) == 8, len(recs)
        names = sorted(expected)
        m = len(names)
        for r in recs:
            exp_addr, sha, ones, bad = expected[r["chunk"]]
            assert not bad, f"selected a dropped/zero frame {r['chunk']}"
            assert r["sha256"] == sha and r["ones"] == ones
            assert hashlib.sha256((out / "synthetic" / f"{r['chunk']}.u8").read_bytes()).hexdigest() == sha
            assert r["target_position"] == ((r["target_index"] * 2 + 1) * m) // 16
            assert r["position"] == r["target_position"] + len(r["skipped"])
        skipped = {s["chunk"]: s["reason"] for r in recs for s in r["skipped"]}
        print("selected", [r["chunk"] for r in recs], "skipped", skipped)
        assert skipped == {"000012": "frame_dropped", "000013": "frame_dropped", "000027": "all_zero"}, skipped
    print("OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
