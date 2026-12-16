#!/usr/bin/env python3
"""Synthetic self-test for the range planner, build slicer and verifier.

Writes a small bax.h5-like HDF5 file with an independent minimal writer
(superblock v0, v1 object headers with a continuation block, symbol-table
groups, multi-level v1 chunk B-trees, deflate, chunks interleaved with
padding), serves its bytes through the planner's curl-config loop, then runs
build_samples and verify_samples and compares against the known values.

Usage: python3 -I selftest.py <empty scratch dir>
"""
from __future__ import annotations

import argparse
import json
import random
import re
import struct
import sys
import zlib
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import bax_plan  # noqa: E402
import build_samples  # noqa: E402
import verify_samples  # noqa: E402

UNDEF = 0xFFFFFFFFFFFFFFFF


class Writer:
    def __init__(self):
        self.buf = bytearray(b"\0" * 128)

    def put(self, data: bytes) -> int:
        self.buf += b"\0" * ((-len(self.buf)) % 8)
        addr = len(self.buf)
        self.buf += data
        return addr

    def junk(self, rng, n):
        self.put(bytes(rng.randrange(256) for _ in range(n)))

    def objhdr(self, msgs, split=None):
        """msgs: list of (type, body). Messages after index `split` go to a
        continuation block."""
        def enc(m):
            t, body = m
            body = body + b"\0" * ((-len(body)) % 8)
            return struct.pack("<HHB3x", t, len(body), 0) + body
        if split is None:
            block = b"".join(enc(m) for m in msgs)
            hdr = struct.pack("<BBHII", 1, 0, len(msgs), 1, len(block)) + b"\0" * 4
            return self.put(hdr + block)
        tail = b"".join(enc(m) for m in msgs[split:])
        cont = self.put(tail)
        head = b"".join(enc(m) for m in msgs[:split]) + enc((0x10, struct.pack("<QQ", cont, len(tail))))
        hdr = struct.pack("<BBHII", 1, 0, len(msgs) + 1, 1, len(head)) + b"\0" * 4
        return self.put(hdr + head)

    def group(self, members: dict) -> int:
        heap = bytearray(b"\0" * 8)
        offs = {}
        for name in sorted(members):
            offs[name] = len(heap)
            nb = name.encode() + b"\0"
            heap += nb + b"\0" * ((-len(nb)) % 8)
        seg = self.put(bytes(heap))
        heap_addr = self.put(b"HEAP" + bytes([0, 0, 0, 0]) + struct.pack("<QQQ", len(heap), UNDEF, seg))
        ents = b"".join(struct.pack("<QQII16x", offs[n], members[n], 0, 0) for n in sorted(members))
        snod = self.put(b"SNOD" + bytes([1, 0]) + struct.pack("<H", len(members)) + ents)
        tree = self.put(b"TREE" + bytes([0, 0]) + struct.pack("<HQQ", 1, UNDEF, UNDEF)
                        + struct.pack("<QQQ", 0, snod, offs[sorted(members)[-1]]))
        return self.objhdr([(0x11, struct.pack("<QQ", tree, heap_addr))])

    def chunk_btree(self, entries, chunk_len, fanout=3):
        """entries: list of (elem_offset, addr, stored_size). Builds a
        multi-level v1 B-tree (type 1, rank-1 dataset)."""
        def key(size, off):
            return struct.pack("<IIQQ", size, 0, off, 0)
        level = [(e[0], e[1], e[2]) for e in entries]  # (first_off, addr, size)
        lvl = 0
        end_off = entries[-1][0] + chunk_len
        while True:
            nodes = []
            for i in range(0, len(level), fanout):
                grp = level[i:i + fanout]
                body = b""
                for first, addr, size in grp:
                    body += key(size if lvl == 0 else 0, first) + struct.pack("<Q", addr)
                nxt_first = level[i + fanout][0] if i + fanout < len(level) else end_off
                body += key(0, nxt_first)
                a = self.put(b"TREE" + bytes([1, lvl]) + struct.pack("<HQQ", len(grp), UNDEF, UNDEF) + body)
                nodes.append((grp[0][0], a, 0))
            if len(nodes) == 1:
                return nodes[0][1]
            level = nodes
            lvl += 1

    def dataset(self, rng, values, code, signed, chunk_len, deflate, interleave=None):
        es = struct.calcsize(code)
        n = len(values)
        entries = []
        for off in range(0, n, chunk_len):
            part = list(values[off:off + chunk_len]) + [0] * max(0, off + chunk_len - n)
            raw = struct.pack(f"<{chunk_len}{code}", *part)
            data = zlib.compress(raw, 6) if deflate else raw
            entries.append((off, self.put(data), len(data)))
            if interleave:
                interleave()
        tree = self.chunk_btree(entries, chunk_len)
        dspace = struct.pack("<BBB5xQ", 1, 1, 0, n)
        dtype = bytes([0x10, 8 if signed else 0, 0, 0]) + struct.pack("<IHH", es, 0, 8 * es)
        layout = struct.pack("<BBBQII", 3, 2, 2, tree, chunk_len, es)
        msgs = [(0x01, dspace), (0x03, dtype), (0x08, layout)]
        if deflate:
            msgs.append((0x0B, struct.pack("<BB6xHHHH", 1, 1, 1, 0, 0, 1) + struct.pack("<II", 6, 0)))
        return self.objhdr(msgs, split=2)

    def finish(self, root_oh):
        sb = b"\x89HDF\r\n\x1a\n" + bytes([0, 0, 0, 0, 0, 8, 8, 0]) + struct.pack("<HHI", 4, 16, 0)
        sb += struct.pack("<QQQQ", 0, UNDEF, len(self.buf), UNDEF)
        sb += struct.pack("<QQII16x", 0, root_oh, 0, 0)
        self.buf[:len(sb)] = sb
        return bytes(self.buf)


def make_file(rng, n_holes=70):
    num = [rng.choice([rng.randrange(100, 999), rng.randrange(1000, 6000), rng.randrange(1000, 40000)])
           for _ in range(n_holes)]
    status = [rng.choice([0, 0, 0, 0, 1, 2, 5]) for _ in range(n_holes)]
    prod = [rng.choice([1, 1, 1, 0, 2]) for _ in range(n_holes)]
    hole = list(range(n_holes))
    total = sum(num)
    vals = []
    for _ in range(total):
        r = rng.random()
        vals.append(0 if r < 0.22 else 65535 if r < 0.221 else min(65534, int(rng.expovariate(1 / 40))))
    w = Writer()
    pbf = w.dataset(rng, vals, "H", False, 16384, True, interleave=lambda: w.junk(rng, rng.randrange(0, 300)))
    t_num = w.dataset(rng, num, "i", True, 16, False)
    t_status = w.dataset(rng, status, "B", False, 16, False)
    t_hole = w.dataset(rng, hole, "I", False, 16, True)
    t_prod = w.dataset(rng, prod, "B", False, 16, False)
    zmw = w.group({"NumEvent": t_num, "HoleStatus": t_status, "HoleNumber": t_hole, "HoleXY": t_hole})
    zmwm = w.group({"Productivity": t_prod})
    bc = w.group({"PreBaseFrames": pbf, "ZMW": zmw, "ZMWMetrics": zmwm, "WidthInFrames": pbf})
    pd = w.group({"BaseCalls": bc})
    root = w.group({"PulseData": pd})
    return w.finish(root), num, status, prod, vals


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("scratch")
    a = ap.parse_args()
    scratch = Path(a.scratch)
    rng = random.Random(1234)
    blob, num, status, prod, vals = make_file(rng)
    nsel = 6
    bax_plan.N_SELECT = nsel
    bax_plan.META_BLOCK = 4096
    verify_samples.N_SELECT = nsel
    import h5range
    h5range.META_BLOCK = 4096

    run = "SRRTEST01"
    data_root = scratch / "data"
    store = data_root / "downloads" / build_samples.DATASET_ID / run / "ranges"
    store.mkdir(parents=True)
    cfg = scratch / "cfg.txt"
    plan_path = store.parent / "plan.json"
    rounds = 0
    while True:
        rounds += 1
        ns = argparse.Namespace(store=str(store), size=len(blob), url="https://example.invalid/x", config=str(cfg),
                                plan=str(plan_path), chunk_list_sha256=None, selected_values=None, chunk_count=None,
                                metadata_only=False)
        rc = bax_plan.cmd_need(ns)
        if rc == 0:
            break
        assert rc == bax_plan.EXIT_NEED and rounds < 40
        text = cfg.read_text()
        for rng_s, out in zip(re.findall(r'range = "(\d+)-(\d+)"', text), re.findall(r'output = "([^"]+)"', text)):
            lo, hi = int(rng_s[0]), int(rng_s[1])
            Path(out).write_bytes(blob[lo:hi + 1])
        bax_plan.cmd_commit(argparse.Namespace(store=str(store)))
    plan = json.loads(plan_path.read_text())

    # expected selection, computed directly from the generator arrays
    exp, off = [], 0
    for i, n in enumerate(num):
        if status[i] == 0 and prod[i] == 1 and n >= 1000 and len(exp) < nsel:
            exp.append((i, off, n))
        off += n
    assert [(p["hole_number"], p["offset"], p["num_event"]) for p in plan["selected"]] == exp, "selection"
    fetched = sum(p.stat().st_size for p in store.iterdir())
    print(f"planner ok rounds={rounds} fetched={fetched} of {len(blob)} bytes")

    src = {"run_accession": run, "size_bytes": str(len(blob)), "chunk_list_sha256": plan["chunk_list_sha256"],
           "selected_values": str(plan["selected_values"]), "chunk_count": str(plan["chunk_count"])}
    sources = scratch / "sources.tsv"
    sources.write_text("\t".join(src) + "\n" + "\t".join(src.values()) + "\n")
    sys.argv = ["build", "--data-root", str(data_root), "--sources", str(sources)]
    build_samples.main()
    sdir = data_root / "samples" / build_samples.DATASET_ID / build_samples.SERIES_ID
    for hole, start, n in exp:
        got = (sdir / f"{run}_hole{hole:05d}.bin").read_bytes()
        assert got == struct.pack(f"<{n}H", *vals[start:start + n]), f"sample {hole} differs from ground truth"
    total = sum(e[2] for e in exp)
    manifest = scratch / "manifest.toml"
    manifest.write_text(f'[[series]]\nid = "{build_samples.SERIES_ID}"\nsample_count = {nsel}\n'
                        f"total_size_bytes = {2 * total}\n")
    sys.argv = ["verify", "--data-root", str(data_root), "--sources", str(sources), "--manifest", str(manifest)]
    verify_samples.main()
    # tamper: verifier must catch a flipped byte
    victim = sdir / f"{run}_hole{exp[0][0]:05d}.bin"
    b = bytearray(victim.read_bytes())
    b[10] ^= 1
    victim.write_bytes(bytes(b))
    try:
        verify_samples.main()
    except SystemExit as e:
        print(f"tamper detected: {e}")
    else:
        raise AssertionError("verifier missed tampered sample")
    print("SELFTEST OK")


if __name__ == "__main__":
    main()
