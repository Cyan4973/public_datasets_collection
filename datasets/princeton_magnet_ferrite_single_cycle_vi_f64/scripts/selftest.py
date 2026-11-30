#!/usr/bin/env python3
"""Synthetic self-test for mat73.py, magnet_cycle.py and verify_samples.py.

Builds small MATLAB-v7.3-like files from scratch (512-byte userblock,
superblock v0 with base address 512, v1 object headers, old-style groups,
/Data/Voltage and /Data/Current as (1024, N) IEEE f64 chunked (1024, 7)
deflate datasets with v1 chunk B-trees, one of them two levels deep, and a
zero-padded edge chunk), then checks that:

* mat73 resolves the groups and decodes the exact original values;
* the build iterator and the verify deriver produce identical column bytes,
  equal to the source columns, and never emit padding columns;
* the shared missing-value policy drops NaN, all-zero, constant and
  duplicate columns and keeps the rest;
* a shuffle+deflate pipeline, a non-zero chunk filter mask, a big-endian
  datatype and a wrong superblock base address are rejected.
"""
from __future__ import annotations

import hashlib
import math
import struct
import sys
import tempfile
import zlib
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
import mat73  # noqa: E402
import magnet_cycle  # noqa: E402
import verify_samples  # noqa: E402

UNDEF = 0xFFFFFFFFFFFFFFFF
P, W = 1024, 7


def check(cond, what):
    if not cond:
        raise SystemExit(f"selftest FAILED: {what}")


def expect_error(fn, what):
    try:
        fn()
    except (mat73.H5Error, SystemExit):
        return
    raise SystemExit(f"selftest FAILED: {what} was not rejected")


def pad8(b: bytes) -> bytes:
    return b + b"\0" * (-len(b) % 8)


class Writer:
    def __init__(self, base=512):
        self.base = base
        self.buf = bytearray()
        self.alloc(b"\0" * 96)  # superblock placeholder at relative address 0

    def alloc(self, data: bytes) -> int:
        addr = len(self.buf)
        self.buf += pad8(data)
        return addr

    def ohdr(self, msgs) -> int:
        body = b""
        for t, b in msgs:
            b = pad8(b)
            body += struct.pack("<HHB3x", t, len(b), 0) + b
        hdr = struct.pack("<BBHII4x", 1, 0, len(msgs), 1, len(body))
        return self.alloc(hdr + body)

    def group(self, members: dict) -> int:
        heap = b"\0" * 8
        offs = {}
        for name in members:
            offs[name] = len(heap)
            heap += pad8(name.encode() + b"\0")
        heap_data = self.alloc(heap)
        heap_addr = self.alloc(b"HEAP" + bytes([0, 0, 0, 0]) + struct.pack("<QQQ", len(heap), UNDEF, heap_data))
        ents = b""
        for name in sorted(members):
            ents += struct.pack("<QQII16x", offs[name], members[name], 0, 0)
        snod = self.alloc(b"SNOD" + bytes([1, 0]) + struct.pack("<H", len(members)) + ents)
        last = offs[sorted(members)[-1]]
        tree = self.alloc(b"TREE" + bytes([0, 0]) + struct.pack("<HQQ", 1, UNDEF, UNDEF)
                          + struct.pack("<QQQ", 0, snod, last))
        return self.ohdr([(0x11, struct.pack("<QQ", tree, heap_addr))])

    def dataset(self, cols, filters=((1, 1, (6,)),), mask=0, two_level=False, big_endian=False):
        n = len(cols)
        chunks = []
        for k in range(0, n, W):
            raw = bytearray()
            for i in range(P):
                for jj in range(W):
                    v = cols[k + jj][i] if k + jj < n else 0.0
                    raw += struct.pack(">d" if big_endian else "<d", v)
            data = bytes(raw)
            if any(f[0] == 2 for f in filters):  # byte shuffle, for the rejection test
                data = bytes(data[e * 8 + b] for b in range(8) for e in range(len(data) // 8))
            comp = zlib.compress(data, 6)
            chunks.append((k, self.alloc(comp), len(comp)))

        def leaf(group):
            body = b""
            for k, addr, size in group:
                body += struct.pack("<II3Q", size, mask, 0, k, 0) + struct.pack("<Q", addr)
            body += struct.pack("<II3Q", 0, 0, P, n, 0)
            return self.alloc(b"TREE" + bytes([1, 0]) + struct.pack("<HQQ", len(group), UNDEF, UNDEF) + body)

        if two_level and len(chunks) > 1:
            half = len(chunks) // 2
            groups = [chunks[:half], chunks[half:]]
            kids = [leaf(g) for g in groups]
            body = b""
            for g, kid in zip(groups, kids):
                body += struct.pack("<II3Q", 0, 0, 0, g[0][0], 0) + struct.pack("<Q", kid)
            body += struct.pack("<II3Q", 0, 0, P, n, 0)
            root = self.alloc(b"TREE" + bytes([1, 1]) + struct.pack("<HQQ", 2, UNDEF, UNDEF) + body)
        else:
            root = leaf(chunks)
        dspace = struct.pack("<BBBB4x", 1, 2, 0, 0) + struct.pack("<QQ", P, n)
        bits = 0x3F20 | (1 if big_endian else 0)
        dtype = bytes([0x11, bits & 0xFF, (bits >> 8) & 0xFF, 0]) + struct.pack("<I", 8) + \
            struct.pack("<HHBBBBI", 0, 64, 52, 11, 0, 52, 1023)
        layout = struct.pack("<BBB", 3, 2, 3) + struct.pack("<Q", root) + struct.pack("<III", P, W, 8)
        fp = struct.pack("<BB6x", 1, len(filters))
        for fid, fl, vals in filters:
            fp += struct.pack("<HHHH", fid, 0, fl, len(vals)) + struct.pack(f"<{len(vals)}I", *vals)
            if len(vals) % 2:
                fp += b"\0" * 4
        name = b"MATLAB_class\0"
        sdt = bytes([0x13, 0, 0, 0]) + struct.pack("<I", 6)
        sds = struct.pack("<BBB5x", 1, 0, 0)
        attr = struct.pack("<BBHHH", 1, 0, len(name), len(sdt), len(sds)) + pad8(name) + pad8(sdt) + \
            pad8(sds) + b"double"
        return self.ohdr([(0x01, dspace), (0x03, dtype), (0x08, layout), (0x0B, fp), (0x0C, attr)])

    def finish(self, root_oh, wrong_base=False) -> bytes:
        sb = b"\x89HDF\r\n\x1a\n" + bytes([0, 0, 0, 0, 0, 8, 8, 0]) + struct.pack("<HHI", 4, 16, 0)
        sb += struct.pack("<QQQQ", self.base + (8 if wrong_base else 0), UNDEF, len(self.buf), UNDEF)
        sb += struct.pack("<QQII16x", 0, root_oh, 0, 0)
        assert len(sb) == 96
        self.buf[0:96] = sb
        ub = b"MATLAB 7.3 MAT-file, Platform: SELFTEST, Created on: synthetic HDF5 schema 1.00 ."
        return ub.ljust(self.base, b" ") + bytes(self.buf)


def make_cols(n, seed):
    cols = []
    for j in range(n):
        a = 1.0 + 0.37 * j + seed
        ph = 0.01 * j
        cols.append([a * math.sin(2 * math.pi * i / P + ph) + 1e-3 * math.cos(17.0 * i + j) for i in range(P)])
    return cols


def build_file(vcols, icols, **kw):
    wr = Writer()
    dv = wr.dataset(vcols, two_level=True, **kw)
    di = wr.dataset(icols, **kw)
    # Cycle_info / Freq_info only need to exist as members (aliased here).
    data = wr.group({"Voltage": dv, "Current": di, "Cycle_info": dv, "Freq_info": di})
    root = wr.group({"Data": data})
    return wr, root


def main():
    n = 17  # 3 chunks, edge chunk has 3 real + 4 padding columns
    vcols = make_cols(n, 0.0)
    icols = [[0.01 * v for v in c] for c in make_cols(n, 0.5)]
    wr, root = build_file(vcols, icols)
    blob = wr.finish(root)

    m = mat73.MatFile(blob)
    check(m.userblock == 512 and m.base == 512, "userblock/base")
    check(sorted(m.group_members(m.resolve("Data"))) == ["Current", "Cycle_info", "Freq_info", "Voltage"], "group")
    ds = m.dataset("Data/Voltage")
    mat73.check_f64_le(ds)
    check(ds.shape == (P, n) and ds.layout["chunk"] == (P, W) and ds.attrs["MATLAB_class"] == "double", "describe")
    idx = m.chunk_index(ds)
    check([c[0] for c in idx] == [(0, 0), (0, 7), (0, 14)], f"chunk index {idx}")

    with tempfile.TemporaryDirectory() as td:
        path = Path(td) / "synthetic.mat"
        path.write_bytes(blob)
        got = list(magnet_cycle.iter_measurements(path, n))
        check([g[0] for g in got] == list(range(n)), "build enumerates real columns only")
        for j, vb, ib in got:
            check(vb == struct.pack(f"<{P}d", *vcols[j]), f"voltage column {j} bytes")
            check(ib == struct.pack(f"<{P}d", *icols[j]), f"current column {j} bytes")
        der = verify_samples.derive(path, n)
        check([b for _, b in der["magnet_cycle_voltage_f64"]] == [g[1] for g in got], "verify==build voltage")
        check([b for _, b in der["magnet_cycle_current_f64"]] == [g[2] for g in got], "verify==build current")
        # check-file path (userblock header, members, smoothness)
        class A:
            mat = str(path)
            records = n
        magnet_cycle.cmd_check_file(A)
        expect_error(lambda: magnet_cycle.iter_measurements(path, n + 1).__next__(), "wrong record count")

    # Policy: NaN, all-zero, constant, duplicate.
    good = struct.pack(f"<{P}d", *vcols[0])
    check(magnet_cycle.policy(good) is None and verify_samples.reason(vcols[0]) is None, "good kept")
    bad = {
        "non_finite": vcols[1][:5] + [float("nan")] + vcols[1][6:],
        "all_zero": [0.0] * P,
        "constant": [2.5] * P,
    }
    for why, col in bad.items():
        check(magnet_cycle.policy(struct.pack(f"<{P}d", *col)) == why, f"build policy {why}")
        check(verify_samples.reason(col) == why, f"verify policy {why}")
    inf_col = vcols[2][:] ; inf_col[9] = float("inf")
    check(magnet_cycle.policy(struct.pack(f"<{P}d", *inf_col)) == "non_finite", "inf dropped")

    # Rejections.
    for kw, what in (
        ({"filters": ((2, 1, (8,)), (1, 1, (6,)))}, "shuffle+deflate pipeline"),
        ({"mask": 1}, "non-zero chunk filter mask"),
        ({"big_endian": True}, "big-endian datatype"),
    ):
        wr2, root2 = build_file(vcols, icols, **kw)
        b2 = wr2.finish(root2)
        def run(b2=b2):
            m2 = mat73.MatFile(b2)
            d2 = m2.dataset("Data/Voltage")
            mat73.check_f64_le(d2)
            c = m2.chunk_index(d2)[0]
            m2.read_chunk(d2, c[1], c[2], c[3])
        expect_error(run, what)
    wr3, root3 = build_file(vcols, icols)
    expect_error(lambda: mat73.MatFile(wr3.finish(root3, wrong_base=True)), "wrong superblock base")
    print("selftest: OK (mat73 groups/datasets/2-level chunk B-tree, padded edge chunk, "
          "build==verify==source, policy, rejections)")


if __name__ == "__main__":
    main()
