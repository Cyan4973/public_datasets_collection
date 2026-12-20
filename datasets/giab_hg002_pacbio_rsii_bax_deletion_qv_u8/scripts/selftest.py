#!/usr/bin/env python3
"""Synthetic self-test for the range planner, build slicer and verifier.

Writes a small bax.h5-like HDF5 file with an independent minimal writer
(superblock v0, v1 object headers with a continuation block, symbol-table
groups, variable-length string attributes in a global heap, multi-level v1
chunk B-trees, deflate, chunks interleaved with padding), serves its bytes
through the planner's curl-config loop, then runs build_samples and
verify_samples and compares against the known values. Also checks that the
planner rejects a P5-C3 BindingKit and a wrong basecaller version.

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

    def gheap(self, strings):
        """Write one global heap collection; return {string: (addr, index)}."""
        body = b""
        idx = {}
        for i, text in enumerate(strings, 1):
            data = text.encode()
            body += struct.pack("<HHIQ", i, 1, 0, len(data)) + data + b"\0" * ((-len(data)) % 8)
            idx[text] = i
        body += struct.pack("<HHIQ", 0, 0, 0, 16)
        coll = b"GCOL" + bytes([1, 0, 0, 0]) + struct.pack("<Q", 16 + len(body)) + body
        addr = self.put(coll)
        return {t: (addr, i) for t, i in idx.items()}

    @staticmethod
    def vlen_attr(name, text, heapref):
        nb = name.encode() + b"\0"
        dt = bytes([0x19, 0x01, 0x00, 0x00]) + struct.pack("<I", 16) + bytes([0x10, 0, 0, 0]) + struct.pack("<IHH", 1, 0, 8)
        ds = bytes([1, 0, 0, 0, 0, 0, 0, 0])
        pad = lambda b: b + b"\0" * ((-len(b)) % 8)  # noqa: E731
        addr, index = heapref
        data = struct.pack("<IQI", len(text.encode()), addr, index)
        return (0x0C, struct.pack("<BBHHH", 1, 0, len(nb), len(dt), len(ds)) + pad(nb) + pad(dt) + pad(ds) + data)

    def group(self, members: dict, extra=()) -> int:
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
        return self.objhdr([(0x11, struct.pack("<QQ", tree, heap_addr))] + list(extra))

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

    def dataset(self, rng, values, code, signed, chunk_len, deflate, interleave=None, extra=()):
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
        return self.objhdr(msgs + list(extra), split=2)

    def finish(self, root_oh):
        sb = b"\x89HDF\r\n\x1a\n" + bytes([0, 0, 0, 0, 0, 8, 8, 0]) + struct.pack("<HHI", 4, 16, 0)
        sb += struct.pack("<QQQQ", 0, UNDEF, len(self.buf), UNDEF)
        sb += struct.pack("<QQII16x", 0, root_oh, 0, 0)
        self.buf[:len(sb)] = sb
        return bytes(self.buf)


MOVIE = "m150101_000000_00000_cTEST_s1_p0"
META_XML = ("\ufeff<?xml version=\"1.0\" encoding=\"utf-8\"?><Metadata xmlns=\"http://pacificbiosciences.com/PAP/Metadata.xsd\">"
            "<InstCtrlVer>2.3.0.0.140640</InstCtrlVer><Sample><Name>HG002new_TEST</Name></Sample>"
            "<BindingKit><Name>DNA/Polymerase Binding Kit P6</Name><PartNumber>100356300</PartNumber></BindingKit>"
            "<SequencingKit><PartNumber>100356200</PartNumber></SequencingKit>"
            "<Primary><ConfigFileName>2-3-0_P6-C4.xml</ConfigFileName></Primary></Metadata>").encode()


def make_file(rng, n_holes=70, binding="100356300", basecaller="2.3.0.0.140640"):
    num = [rng.choice([rng.randrange(100, 999), rng.randrange(1000, 6000), rng.randrange(1000, 40000)])
           for _ in range(n_holes)]
    status = [rng.choice([0, 0, 0, 0, 1, 2, 5]) for _ in range(n_holes)]
    prod = [rng.choice([1, 1, 1, 0, 2]) for _ in range(n_holes)]
    hole = list(range(n_holes))
    total = sum(num)
    dqv = [17 if rng.random() < 0.83 else rng.randrange(0, 15) for _ in range(total)]
    mqv = [100 if rng.random() < 0.14 else min(66, int(rng.gauss(20, 8)) if rng.random() < 0.99 else 0) for _ in range(total)]
    mqv = [max(0, v) for v in mqv]
    w = Writer()
    strings = ["Phred QV", "NumEvent", "Probability of deletion error prior to the current base",
               "Probability of merged-pulse error at the current base",
               "Standard Phred encoding: QV = -10 * log10(p) - where p is the probability of error",
               basecaller, binding, "100356200", MOVIE]
    hr = w.gheap(strings)
    qv_attrs = lambda desc: [Writer.vlen_attr("Description", desc, hr[desc]),  # noqa: E731
                             Writer.vlen_attr("UnitsOrEncoding", "Phred QV", hr["Phred QV"]),
                             Writer.vlen_attr("IndexField", "NumEvent", hr["NumEvent"])]
    junk = lambda: w.junk(rng, rng.randrange(0, 300))  # noqa: E731
    t_del = w.dataset(rng, dqv, "B", False, 16384, True, interleave=junk, extra=qv_attrs(strings[2]))
    t_merge = w.dataset(rng, mqv, "B", False, 16384, True, interleave=junk, extra=qv_attrs(strings[3]))
    t_num = w.dataset(rng, num, "i", True, 16, False)
    t_status = w.dataset(rng, status, "B", False, 16, False)
    t_hole = w.dataset(rng, hole, "I", False, 16, True)
    t_prod = w.dataset(rng, prod, "B", False, 16, False)
    zmw = w.group({"NumEvent": t_num, "HoleStatus": t_status, "HoleNumber": t_hole, "HoleXY": t_hole})
    zmwm = w.group({"Productivity": t_prod})
    bc = w.group({"DeletionQV": t_del, "MergeQV": t_merge, "ZMW": zmw, "ZMWMetrics": zmwm, "InsertionQV": t_del},
                 extra=[Writer.vlen_attr("ChangeListID", basecaller, hr[basecaller]),
                        Writer.vlen_attr("QVDecoding", strings[4], hr[strings[4]])])
    pd = w.group({"BaseCalls": bc})
    runinfo = w.group({"Dummy": t_prod}, extra=[Writer.vlen_attr("MovieName", MOVIE, hr[MOVIE]),
                                               Writer.vlen_attr("BindingKit", binding, hr[binding]),
                                               Writer.vlen_attr("SequencingKit", "100356200", hr["100356200"])])
    scan = w.group({"RunInfo": runinfo})
    root = w.group({"PulseData": pd, "ScanData": scan})
    return w.finish(root), num, status, prod, {"deletion_qv_u8": dqv, "merge_qv_u8": mqv}


def serve(blob, store, cfg, plan_path):
    rounds = 0
    while True:
        rounds += 1
        ns = argparse.Namespace(store=str(store), size=len(blob), url="https://example.invalid/x", config=str(cfg),
                                plan=str(plan_path), movie=MOVIE, selected_values=None, last_selected_hole=None,
                                pin=None, metadata_only=False)
        rc = bax_plan.cmd_need(ns)
        if rc == 0:
            return rounds
        assert rc == bax_plan.EXIT_NEED and rounds < 40
        text = cfg.read_text()
        for rng_s, out in zip(re.findall(r'range = "(\d+)-(\d+)"', text), re.findall(r'output = "([^"]+)"', text)):
            lo, hi = int(rng_s[0]), int(rng_s[1])
            Path(out).write_bytes(blob[lo:hi + 1])
        bax_plan.cmd_commit(argparse.Namespace(store=str(store)))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("scratch")
    a = ap.parse_args()
    scratch = Path(a.scratch)
    rng = random.Random(1234)
    blob, num, status, prod, vals = make_file(rng)
    nsel = 6
    bax_plan.N_SELECT = nsel
    verify_samples.N_SELECT = nsel
    import h5range
    h5range.META_BLOCK = 4096

    # negative controls: P5 binding kit and another basecaller build must be refused
    for kw, label in (({"binding": "100256000"}, "P5 binding kit"), ({"basecaller": "2.1.0.0.127000"}, "basecaller")):
        bad, *_ = make_file(random.Random(99), n_holes=20, **kw)
        st = scratch / f"neg_{label.split()[0]}" / "ranges"
        st.mkdir(parents=True)
        try:
            serve(bad, st, scratch / "cfg_neg.txt", st.parent / "plan.json")
        except h5range.H5Error as e:
            print(f"rejected {label}: {e}")
        else:
            raise AssertionError(f"planner accepted {label}")

    run = "SRRTEST01"
    data_root = scratch / "data"
    store = data_root / "downloads" / build_samples.DATASET_ID / run / "ranges"
    store.mkdir(parents=True)
    (store.parent / "metadata.xml").write_bytes(META_XML)
    plan_path = store.parent / "plan.json"
    rounds = serve(blob, store, scratch / "cfg.txt", plan_path)
    plan = json.loads(plan_path.read_text())

    exp, off = [], 0
    for i, n in enumerate(num):
        if status[i] == 0 and prod[i] == 1 and n >= 1000 and len(exp) < nsel:
            exp.append((i, off, n))
        off += n
    assert [(p["hole_number"], p["offset"], p["num_event"]) for p in plan["selected"]] == exp, "selection"
    fetched = sum(p.stat().st_size for p in store.iterdir())
    print(f"planner ok rounds={rounds} fetched={fetched} of {len(blob)} bytes")

    cols = ["run_accession", "movie", "size_bytes", "n_holes", "qv_length", "selected_values", "last_selected_hole"]
    src = {"run_accession": run, "movie": MOVIE, "size_bytes": str(len(blob)), "n_holes": str(len(num)),
           "qv_length": str(sum(num)), "selected_values": str(plan["selected_values"]),
           "last_selected_hole": str(plan["last_selected_hole"])}
    for sid, pcols in build_samples.PIN_COLUMNS.items():
        for field, col in zip(("chunk_count", "chunk_bytes", "chunk_list_sha256"), pcols):
            src[col] = str(plan["series"][sid][field])
            cols.append(col)
    sources = scratch / "sources.tsv"
    sources.write_text("\t".join(cols) + "\n" + "\t".join(src[c] for c in cols) + "\n")
    sys.argv = ["build", "--data-root", str(data_root), "--sources", str(sources)]
    build_samples.main()
    sroot = data_root / "samples" / build_samples.DATASET_ID
    for sid, v in vals.items():
        for hole, start, n in exp:
            got = (sroot / sid / f"{run}_hole{hole:05d}.bin").read_bytes()
            assert got == bytes(v[start:start + n]), f"{sid} sample {hole} differs from ground truth"
    total = sum(e[2] for e in exp)
    manifest = scratch / "manifest.toml"
    manifest.write_text(f"sample_count = {2 * nsel}\ntotal_size_bytes = {2 * total}\n" + "".join(
        f'[[series]]\nid = "{sid}"\nsample_count = {nsel}\ntotal_size_bytes = {total}\n' for sid in vals))
    sys.argv = ["verify", "--data-root", str(data_root), "--sources", str(sources), "--manifest", str(manifest)]
    verify_samples.main()
    for sid in vals:
        victim = sroot / sid / f"{run}_hole{exp[0][0]:05d}.bin"
        orig = victim.read_bytes()
        b = bytearray(orig)
        b[10] ^= 1
        victim.write_bytes(bytes(b))
        try:
            verify_samples.main()
        except SystemExit as e:
            print(f"tamper detected ({sid}): {e}")
        else:
            raise AssertionError("verifier missed tampered sample")
        victim.write_bytes(orig)
    print("SELFTEST OK")


if __name__ == "__main__":
    main()
