#!/usr/bin/env python3
"""Independent verifier for the RS II PreBaseFrames samples.

Deliberately does not import the build helpers: it re-implements the small
HDF5 subset (superblock v0, v1 object headers, symbol-table groups, v1 chunk
B-tree, deflate) over the cached byte ranges, re-derives the ZMW selection
from NumEvent / HoleStatus / Productivity, re-slices every selected ZMW and
requires byte equality with the emitted sample files, then checks the index,
manifest totals and non-degeneracy.
"""
from __future__ import annotations

import argparse
import bisect
import csv
import hashlib
import json
import os
import re
import struct
import sys
import tomllib
import zlib
from pathlib import Path

DATASET_ID = "ncbi_sra_prjna281410_pacbio_rsii_prebaseframes_u16"
SERIES_ID = "prebaseframes_u16"
N_SELECT = 1500
MIN_EVENTS = 1000


class Sparse:
    def __init__(self, root: Path, size: int):
        spans = []
        for name in os.listdir(root):
            m = re.fullmatch(r"(\d+)_(\d+)\.bin", name)
            if m:
                spans.append((int(m.group(1)), int(m.group(2)), root / name))
        spans.sort()
        self.spans = spans
        self.keys = [s[0] for s in spans]
        self.longest = max(s[1] for s in spans)
        self.size = size

    def get(self, off, n):
        j = bisect.bisect_right(self.keys, off) - 1
        while j >= 0 and self.spans[j][0] + self.longest >= off:
            s, ln, path = self.spans[j]
            if off + n <= s + ln:
                with open(path, "rb") as fh:
                    fh.seek(off - s)
                    return fh.read(n)
            j -= 1
        raise SystemExit(f"bytes {off}+{n} not present in local range cache")


def le(fmt, b, p=0):
    return struct.unpack_from("<" + fmt, b, p)


def header_messages(sp: Sparse, addr):
    ver, _, count, _, size = le("BBHII", sp.get(addr, 16))
    assert ver == 1, f"object header version {ver}"
    pending, found = [(addr + 16, size)], []
    while pending:
        off, ln = pending.pop()
        blk = sp.get(off, ln)
        p = 0
        while p + 8 <= ln and len(found) < count:
            t, sz = le("HH", blk, p)
            body = blk[p + 8:p + 8 + sz]
            p += 8 + sz
            found.append((t, body))
            if t == 0x10:
                pending.append(le("QQ", body))
    return found


def lookup(sp: Sparse, root, path):
    addr = root
    for name in path.strip("/").split("/"):
        stab = [b for t, b in header_messages(sp, addr) if t == 0x11][0]
        tree, heap = le("QQ", stab)
        hh = sp.get(heap, 32)
        assert hh[:4] == b"HEAP"
        dsize, _, daddr = le("QQQ", hh, 8)
        names = sp.get(daddr, dsize)
        stack, nxt = [tree], None
        while stack and nxt is None:
            node = stack.pop()
            hd = sp.get(node, 24)
            assert hd[:4] == b"TREE" and hd[4] == 0
            used = le("H", hd, 6)[0]
            kids = [le("Q", sp.get(node + 24 + 8 + 16 * i, 8))[0] for i in range(used)]
            if hd[5]:
                stack.extend(kids)
                continue
            for snod in kids:
                sh = sp.get(snod, 8)
                assert sh[:4] == b"SNOD"
                cnt = le("H", sh, 6)[0]
                tab = sp.get(snod + 8, 40 * cnt)
                for e in range(cnt):
                    lno, oh = le("QQ", tab, 40 * e)
                    if names[lno:names.index(b"\0", lno)].decode() == name:
                        nxt = oh
        if nxt is None:
            raise SystemExit(f"{path}: member {name} not found")
        addr = nxt
    return addr


def describe(sp: Sparse, root, path):
    d = {"filters": []}
    for t, b in header_messages(sp, lookup(sp, root, path)):
        if t == 1:
            rank = b[1]
            d["dims"] = le("Q" * rank, b, 8 if b[0] == 1 else 4)
        elif t == 3:
            d["class"] = b[0] & 15
            d["le"] = not (b[1] & 1)
            d["signed"] = bool(b[1] & 8)
            d["size"] = le("I", b, 4)[0]
        elif t == 8:
            assert b[0] == 3 and b[1] == 2, f"{path}: expected chunked v3 layout"
            d["tree"] = le("Q", b, 3)[0]
            d["chunk"] = le("I" * b[2], b, 11)
        elif t == 11:
            nf = b[1]
            p = 8
            for _ in range(nf):
                fid, nlen, _fl, ncv = le("HHHH", b, p)
                p += 8 + nlen + 4 * ncv + (4 if ncv % 2 else 0)
                d["filters"].append(fid)
    return d


def leaves(sp: Sparse, d, upto):
    """All (elem_offset, addr, size, mask) chunks with offset < upto."""
    out, stack = [], [d["tree"]]
    ks = 24
    while stack:
        node = stack.pop()
        hd = sp.get(node, 24)
        assert hd[:4] == b"TREE" and hd[4] == 1
        lvl, used = hd[5], le("H", hd, 6)[0]
        raw = sp.get(node + 24, used * (ks + 8) + ks)
        ents = []
        for i in range(used + 1):
            sz, mask, eo, _ = le("IIQQ", raw, i * (ks + 8))
            child = le("Q", raw, i * (ks + 8) + ks)[0] if i < used else None
            ents.append((eo, child, sz, mask))
        for i in range(used):
            eo, child, sz, mask = ents[i]
            if eo >= upto:
                continue
            if lvl:
                stack.append(child)
            else:
                out.append((eo, child, sz, mask))
    out.sort()
    return out


def read_small(sp: Sparse, d):
    n = d["dims"][0]
    cl = d["chunk"][0]
    code = {(1, False): "B", (4, True): "i", (4, False): "I"}[(d["size"], d["signed"])]
    buf = b""
    for i, (eo, addr, sz, mask) in enumerate(leaves(sp, d, n)):
        assert eo == i * cl
        raw = sp.get(addr, sz)
        if d["filters"] and not (mask & 1):
            raw = zlib.decompress(raw)
        buf += raw
    return struct.unpack(f"<{n}{code}", buf[:n * d["size"]])


def verify_run(data_root: Path, src, index_rows, sample_dir):
    run = src["run_accession"]
    size = int(src["size_bytes"])
    sp = Sparse(data_root / "downloads" / DATASET_ID / run / "ranges", size)
    sb = sp.get(0, 96)
    assert sb[:8] == b"\x89HDF\r\n\x1a\n" and sb[8] == 0, "superblock"
    assert le("Q", sb, 40)[0] == size, "superblock EOF != pinned size"
    root = le("Q", sb, 64)[0]
    bc = "PulseData/BaseCalls/"
    pbf = describe(sp, root, bc + "PreBaseFrames")
    assert pbf["class"] == 0 and pbf["size"] == 2 and pbf["le"] and not pbf["signed"], "PreBaseFrames dtype"
    assert len(pbf["dims"]) == 1 and pbf["chunk"] == (16384, 2) and pbf["filters"] == [1], "PreBaseFrames layout"
    tabs = {}
    for key in ("ZMW/NumEvent", "ZMW/HoleStatus", "ZMW/HoleNumber", "ZMWMetrics/Productivity"):
        tabs[key] = read_small(sp, describe(sp, root, bc + key))
    num = tabs["ZMW/NumEvent"]
    assert sum(num) == pbf["dims"][0], "sum(NumEvent) != PreBaseFrames length"
    assert len({len(v) for v in tabs.values()}) == 1
    sel, off = [], 0
    for i, n in enumerate(num):
        if (len(sel) < N_SELECT and tabs["ZMW/HoleStatus"][i] == 0
                and tabs["ZMWMetrics/Productivity"][i] == 1 and n >= MIN_EVENTS):
            sel.append((tabs["ZMW/HoleNumber"][i], off, n))
        off += n
    assert len(sel) == N_SELECT
    assert sum(s[2] for s in sel) == int(src["selected_values"]), "selected value total != pin"
    cl = 16384
    chunks = {eo // cl: (addr, sz, mask) for eo, addr, sz, mask in leaves(sp, pbf, sel[-1][1] + sel[-1][2])}
    cache = {}
    zeros = 0
    for hole, start, n in sel:
        name = f"{run}_hole{hole:05d}.bin"
        out = bytearray()
        for k in range(start // cl, (start + n - 1) // cl + 1):
            if k not in cache:
                cache.clear()
                addr, sz, mask = chunks[k]
                cache[k] = zlib.decompress(sp.get(addr, sz)) if not (mask & 1) else sp.get(addr, sz)
                assert len(cache[k]) == 2 * cl
            a = max(start, k * cl) - k * cl
            b = min(start + n, (k + 1) * cl) - k * cl
            out += cache[k][2 * a:2 * b]
        got = (sample_dir / name).read_bytes()
        if got != out:
            raise SystemExit(f"{name}: sample bytes differ from independent re-decode")
        row = index_rows.pop(name, None)
        if row is None:
            raise SystemExit(f"{name}: missing index row")
        if (row["value_count"] != n or row["sample_size_bytes"] != 2 * n or row["hole_number"] != hole
                or row["sha256"] != hashlib.sha256(out).hexdigest()):
            raise SystemExit(f"{name}: index row mismatch")
        vals = struct.unpack(f"<{n}H", out)
        if len(set(vals)) < 10:
            raise SystemExit(f"{name}: degenerate sample ({len(set(vals))} distinct values)")
        if row["min"] != min(vals) or row["max"] != max(vals):
            raise SystemExit(f"{name}: min/max mismatch")
        zeros += vals.count(0)
    total = sum(s[2] for s in sel)
    print(f"{run}: ok samples={len(sel)} values={total} zero_fraction={zeros / total:.4f}", flush=True)
    return len(sel), total, zeros


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-root", required=True)
    ap.add_argument("--sources", required=True)
    ap.add_argument("--manifest", required=True)
    a = ap.parse_args()
    data_root = Path(a.data_root)
    sample_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    index_rows = {}
    with (data_root / "index" / DATASET_ID / "samples.jsonl").open() as fh:
        for line in fh:
            r = json.loads(line)
            for k, v in (("dataset_id", DATASET_ID), ("series_id", SERIES_ID), ("numeric_kind", "uint"),
                         ("bit_width", 16), ("endianness", "little"), ("element_size_bytes", 2)):
                if r[k] != v:
                    raise SystemExit(f"index field {k}={r[k]!r}")
            p = data_root / r["sample_path"]
            if not p.is_file() or p.stat().st_size != r["sample_size_bytes"]:
                raise SystemExit(f"{r['sample_path']}: missing or wrong size")
            index_rows[Path(r["sample_path"]).name] = r
    on_disk = set(os.listdir(sample_dir))
    if on_disk != set(index_rows):
        raise SystemExit("sample directory and index disagree")
    with open(a.sources, newline="") as fh:
        sources = list(csv.DictReader(fh, delimiter="\t"))
    n_samples = n_values = n_zero = 0
    per_run_vals = []
    for src in sources:
        s, v, z = verify_run(data_root, src, index_rows, sample_dir)
        n_samples += s
        n_values += v
        n_zero += z
        per_run_vals.append(v)
    if index_rows:
        raise SystemExit(f"{len(index_rows)} index rows not accounted for")
    zf = n_zero / n_values
    if not 0.05 <= zf <= 0.5:
        raise SystemExit(f"zero fraction {zf:.3f} outside expected 0.05-0.5")
    man = tomllib.loads(Path(a.manifest).read_text())
    ser = [s for s in man["series"] if s["id"] == SERIES_ID][0]
    if ser["sample_count"] != n_samples or ser["total_size_bytes"] != 2 * n_values:
        raise SystemExit(f"manifest totals {ser['sample_count']}/{ser['total_size_bytes']} != "
                         f"realized {n_samples}/{2 * n_values}")
    lens = sorted(r for r in per_run_vals)
    print(f"verify ok runs={len(sources)} samples={n_samples} values={n_values} bytes={2 * n_values} "
          f"zero_fraction={zf:.4f} per_run_values={lens}")


if __name__ == "__main__":
    main()
